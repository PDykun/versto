/**
 * In-page capture helper injected via chrome.scripting.executeScript / browser.scripting.executeScript.
 * Captures current page HTML, active text/HTML selection, and bounded same-origin inline images.
 */
(function () {
  "use strict";

  const MAX_HTML_CHARS = 3500000;
  const MAX_INLINE_IMAGES = 12;
  const MAX_SINGLE_IMAGE_CHARS = 450000;
  const MAX_TOTAL_IMAGE_CHARS = 3000000;

  function captureSelectionHtml() {
    const sel = window.getSelection && window.getSelection();
    if (!sel || sel.rangeCount === 0 || sel.isCollapsed) {
      return { html: "", text: "" };
    }
    const text = String(sel.toString() || "").trim();
    if (!text) {
      return { html: "", text: "" };
    }
    const container = document.createElement("div");
    for (let i = 0; i < sel.rangeCount; i += 1) {
      container.appendChild(sel.getRangeAt(i).cloneContents());
    }
    return {
      html: container.innerHTML.trim(),
      text,
    };
  }

  function collectInlineImages() {
    const result = {};
    let totalChars = 0;
    let count = 0;
    const imgs = document.querySelectorAll("article img, main img, img");
    const seen = new Set();

    for (const img of imgs) {
      if (count >= MAX_INLINE_IMAGES || totalChars >= MAX_TOTAL_IMAGE_CHARS) {
        break;
      }
      const src = img.currentSrc || img.getAttribute("src") || "";
      if (!src || seen.has(src) || src.startsWith("data:")) {
        continue;
      }
      seen.add(src);
      if (!img.complete || img.naturalWidth < 120 || img.naturalHeight < 80) {
        continue;
      }
      try {
        const w = Math.min(img.naturalWidth, 1400);
        const scale = w / img.naturalWidth;
        const h = Math.max(1, Math.round(img.naturalHeight * scale));
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        if (!ctx) continue;
        ctx.drawImage(img, 0, 0, w, h);
        const dataUrl = canvas.toDataURL("image/jpeg", 0.85);
        if (dataUrl.length <= MAX_SINGLE_IMAGE_CHARS && totalChars + dataUrl.length <= MAX_TOTAL_IMAGE_CHARS) {
          result[src] = dataUrl;
          totalChars += dataUrl.length;
          count += 1;
        }
      } catch (_tainted) {
        // Cross-origin image without CORS: Versto backend will fetch it safely with SSRF checks.
      }
    }
    return result;
  }

  function capturePage(options) {
    const opts = options || {};
    const selection = captureSelectionHtml();
    let html = "";
    if (!opts.selectionOnly) {
      const rawHtml = document.documentElement ? document.documentElement.outerHTML : "";
      html = rawHtml.length > MAX_HTML_CHARS ? rawHtml.slice(0, MAX_HTML_CHARS) : rawHtml;
    }
    const inlineImages =
      !opts.selectionOnly && opts.includeImages ? collectInlineImages() : {};

    return {
      url: String(window.location.href || ""),
      title: String(document.title || "").trim(),
      html,
      selection_html: selection.html,
      selection_text: selection.text,
      has_selection: Boolean(selection.text),
      inline_images: inlineImages,
    };
  }

  if (typeof window !== "undefined") {
    window.__verstoCapturePage = capturePage;
  }
})();
