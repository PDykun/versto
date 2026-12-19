/**
 * Send to Versto — Popup controller (RU/EN).
 */
(function (root) {
  "use strict";

  const ext = root.VerstoExt.raw;
  const RU = String(navigator.language || "en").toLowerCase().startsWith("ru");

  const STR = RU
    ? {
        online: "Versto онлайн",
        offline: "Versto оффлайн",
        noToken: "Нужен токен",
        needTokenText: "Вставьте токен веб-клиппера из Настроек Versto (Доставка → Браузерное расширение).",
        openSettings: "Открыть настройки",
        lblAction: "После сохранения",
        actQueue: "Библиотека + очередь",
        actLibrary: "Только библиотека",
        lblImages: "Встраивать иллюстрации",
        sendPage: "Отправить страницу в Versto",
        sendSelection: "Отправить выделенный фрагмент",
        digestBtn: "Собрать дайджест вкладок…",
        digestHint: "Выберите вкладки текущего окна для сборки в единый FB2-дайджест:",
        digestTitlePlaceholder: "Название дайджеста",
        digestSend: "Отправить дайджест",
        dupTitle: "Эта статья уже сохранена в Versto",
        dupMeta: "Сохранено ранее: {title}",
        dupOverwrite: "Обновить",
        dupCopy: "Сохранить копией",
        sending: "Отправка в Versto…",
        saved: "Сохранено: «{title}»",
        savedDigest: "Дайджест «{title}» ({count} ст.) сохранён",
        queuedOffline: "Versto недоступен — добавлено в офлайн-очередь ({count}).",
        queueLabel: "В офлайн-очереди: {count}",
        queueFlush: "Отправить сейчас",
        queueFlushed: "Отправлено из очереди: {sent} (осталось: {remaining}).",
        errUnsupportedPage: "Эту служебную страницу браузера нельзя отправить.",
        errAuth: "Неверный токен доступа. Проверьте X-Versto-Clipper-Token в настройках.",
        errTabsPerm: "Для сборки дайджеста нужен доступ к списку вкладок (разрешение tabs).",
        errNoTabsSelected: "Отметьте хотя бы одну вкладку.",
        errGeneric: "Ошибка: {msg}",
      }
    : {
        online: "Versto online",
        offline: "Versto offline",
        noToken: "Token needed",
        needTokenText: "Paste your Web Clipper token from Versto Settings (Delivery → Browser Extension).",
        openSettings: "Open Settings",
        lblAction: "After saving",
        actQueue: "Library + Queue",
        actLibrary: "Library Only",
        lblImages: "Include images",
        sendPage: "Send Page to Versto",
        sendSelection: "Send Highlighted Selection",
        digestBtn: "Collect Tabs into Digest…",
        digestHint: "Pick tabs from this window to bundle into a single FB2 digest:",
        digestTitlePlaceholder: "Digest title",
        digestSend: "Send Digest",
        dupTitle: "This article is already saved in Versto",
        dupMeta: "Existing entry: {title}",
        dupOverwrite: "Overwrite",
        dupCopy: "Save as Copy",
        sending: "Sending to Versto…",
        saved: "Saved: “{title}”",
        savedDigest: "Digest “{title}” ({count} articles) saved",
        queuedOffline: "Versto is offline — queued locally ({count} pending).",
        queueLabel: "Offline queue: {count}",
        queueFlush: "Retry Now",
        queueFlushed: "Flushed {sent} item(s) (remaining: {remaining}).",
        errUnsupportedPage: "This browser internal page cannot be clipped.",
        errAuth: "Invalid clipper token. Check X-Versto-Clipper-Token in Settings.",
        errTabsPerm: "Tab list permission (tabs) is required to build a multi-tab digest.",
        errNoTabsSelected: "Select at least one tab.",
        errGeneric: "Error: {msg}",
      };

  function fmt(template, vars) {
    return String(template).replace(/\{(\w+)\}/g, (_m, k) => (vars && vars[k] !== undefined ? String(vars[k]) : ""));
  }

  function $(id) {
    return document.getElementById(id);
  }

  let currentSettings = null;
  let activeTab = null;
  let cachedCapture = null;
  let isOnline = false;

  function showFeedback(text, kind) {
    const el = $("feedback");
    el.textContent = text;
    el.className = "feedback " + (kind || "ok");
    el.classList.remove("hidden");
  }

  function hideFeedback() {
    $("feedback").classList.add("hidden");
  }

  function setBusy(busy) {
    $("btnSendPage").disabled = busy;
    $("btnSendSelection").disabled = busy;
    $("btnDupOverwrite").disabled = busy;
    $("btnDupCopy").disabled = busy;
    $("btnSendDigest").disabled = busy;
  }

  function setStatusPill(text, cls) {
    const el = $("statusPill");
    el.textContent = text;
    el.className = "pill " + cls;
  }

  function applyStaticStrings() {
    $("needTokenText").textContent = STR.needTokenText;
    $("btnOpenOptionsFromBanner").textContent = STR.openSettings;
    $("lblAction").textContent = STR.lblAction;
    $("segQueue").textContent = STR.actQueue;
    $("segLibrary").textContent = STR.actLibrary;
    $("lblImages").textContent = STR.lblImages;
    $("btnSendPage").textContent = STR.sendPage;
    $("btnSendSelection").textContent = STR.sendSelection;
    $("btnDigestToggle").textContent = STR.digestBtn;
    $("digestHint").textContent = STR.digestHint;
    $("digestTitleInput").placeholder = STR.digestTitlePlaceholder;
    $("btnSendDigest").textContent = STR.digestSend;
    $("duplicateTitle").textContent = STR.dupTitle;
    $("btnDupOverwrite").textContent = STR.dupOverwrite;
    $("btnDupCopy").textContent = STR.dupCopy;
    $("btnFlushQueue").textContent = STR.queueFlush;
  }

  function setActionToggleUI(action) {
    const isLib = action === "library";
    $("segQueue").classList.toggle("active", !isLib);
    $("segLibrary").classList.toggle("active", isLib);
  }

  async function refreshQueueBox() {
    const queue = await root.VerstoClient.loadOfflineQueue();
    if (queue.length > 0) {
      $("queueText").textContent = fmt(STR.queueLabel, { count: queue.length });
      $("queueBox").classList.remove("hidden");
    } else {
      $("queueBox").classList.add("hidden");
    }
  }

  function isHttpUrl(url) {
    return /^https?:\/\//i.test(String(url || ""));
  }

  async function captureActiveTab(selectionOnly) {
    if (!activeTab || !activeTab.id) {
      throw new Error(STR.errUnsupportedPage);
    }
    const resp = await root.VerstoExt.sendRuntimeMessage({
      type: "CAPTURE_TAB",
      tabId: activeTab.id,
      options: {
        selectionOnly: Boolean(selectionOnly),
        includeImages: Boolean($("chkImages").checked),
      },
    });
    if (!resp || !resp.ok || !resp.data) {
      throw new Error((resp && resp.error) || STR.errUnsupportedPage);
    }
    return resp.data;
  }

  async function sendCurrent(options) {
    const opts = options || {};
    hideFeedback();
    if (!activeTab || !isHttpUrl(activeTab.url)) {
      showFeedback(STR.errUnsupportedPage, "err");
      return;
    }
    setBusy(true);
    showFeedback(STR.sending, "ok");

    try {
      const captured = await captureActiveTab(Boolean(opts.selectionOnly));
      const payload = {
        url: captured.url || activeTab.url,
        title: captured.title || activeTab.title || "",
        action: currentSettings.defaultAction,
        include_images: Boolean($("chkImages").checked),
        on_duplicate: opts.onDuplicate || "copy",
      };
      if (opts.selectionOnly && captured.selection_html) {
        payload.selection_html = captured.selection_html;
      } else {
        payload.html = captured.html;
        if (payload.include_images && captured.inline_images) {
          payload.inline_images = captured.inline_images;
        }
      }

      const snap = await root.VerstoClient.submitClip(currentSettings, payload);
      if (snap.status === "done") {
        $("duplicateBox").classList.add("hidden");
        const title = (snap.result && snap.result.title) || payload.title || payload.url;
        showFeedback(fmt(STR.saved, { title }), "ok");
      } else if (snap.status === "duplicate") {
        const existingTitle = (snap.existing && snap.existing.title) || payload.title;
        $("duplicateMeta").textContent = fmt(STR.dupMeta, { title: existingTitle });
        $("duplicateBox").classList.remove("hidden");
        hideFeedback();
      } else {
        showFeedback(fmt(STR.errGeneric, { msg: snap.error || snap.status || "failed" }), "err");
      }
    } catch (err) {
      if (err && err.code === "OFFLINE") {
        const q = await root.VerstoClient.enqueueOfflineItem("clip", {
          url: activeTab.url,
          title: activeTab.title || "",
          action: currentSettings.defaultAction,
          include_images: Boolean($("chkImages").checked),
          on_duplicate: opts.onDuplicate || "copy",
        });
        showFeedback(fmt(STR.queuedOffline, { count: q.length }), "warn");
        await refreshQueueBox();
      } else if (err && err.code === "UNAUTHORIZED") {
        showFeedback(STR.errAuth, "err");
      } else {
        showFeedback(fmt(STR.errGeneric, { msg: err && err.message ? err.message : String(err) }), "err");
      }
    } finally {
      setBusy(false);
    }
  }

  async function openDigestPicker() {
    const panel = $("digestPanel");
    if (!panel.classList.contains("hidden")) {
      panel.classList.add("hidden");
      return;
    }
    const granted = await root.VerstoExt.requestOptionalPermission(["tabs"]);
    if (!granted) {
      showFeedback(STR.errTabsPerm, "warn");
      return;
    }
    const tabs = await root.VerstoExt.tabsQuery({ currentWindow: true });
    const httpTabs = tabs.filter((t) => isHttpUrl(t.url));
    const list = $("tabsList");
    list.textContent = "";
    for (const t of httpTabs) {
      const lbl = document.createElement("label");
      lbl.className = "tab-item";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.value = String(t.id);
      cb.dataset.url = t.url || "";
      cb.dataset.title = t.title || t.url || "";
      cb.checked = Boolean(t.active || t.highlighted);
      const span = document.createElement("span");
      span.textContent = t.title || t.url;
      lbl.appendChild(cb);
      lbl.appendChild(span);
      list.appendChild(lbl);
    }
    const today = new Date().toISOString().slice(0, 10);
    $("digestTitleInput").value = (RU ? "Веб-дайджест " : "Web Digest ") + today;
    panel.classList.remove("hidden");
  }

  async function sendDigest() {
    hideFeedback();
    const checks = Array.from($("tabsList").querySelectorAll("input[type=checkbox]:checked"));
    if (!checks.length) {
      showFeedback(STR.errNoTabsSelected, "warn");
      return;
    }
    setBusy(true);
    showFeedback(STR.sending, "ok");

    const items = [];
    for (const cb of checks) {
      const tabId = Number.parseInt(cb.value, 10);
      let html = "";
      try {
        const resp = await root.VerstoExt.sendRuntimeMessage({
          type: "CAPTURE_TAB",
          tabId,
          options: { selectionOnly: false, includeImages: false },
        });
        if (resp && resp.ok && resp.data && resp.data.html) {
          html = resp.data.html;
        }
      } catch (_e) {
        // Fallback to URL-only fetch on Versto backend.
      }
      items.push({
        url: cb.dataset.url || "",
        title: cb.dataset.title || "",
        html: html || undefined,
      });
    }

    const payload = {
      title: $("digestTitleInput").value.trim() || "Web Digest",
      action: currentSettings.defaultAction,
      include_images: Boolean($("chkImages").checked),
      items,
    };

    try {
      const snap = await root.VerstoClient.submitDigest(currentSettings, payload);
      if (snap.status === "done") {
        const res = snap.result || {};
        showFeedback(
          fmt(STR.savedDigest, {
            title: res.title || payload.title,
            count: res.articles_count || items.length,
          }),
          "ok"
        );
        $("digestPanel").classList.add("hidden");
      } else {
        showFeedback(fmt(STR.errGeneric, { msg: snap.error || snap.status || "failed" }), "err");
      }
    } catch (err) {
      if (err && err.code === "OFFLINE") {
        const q = await root.VerstoClient.enqueueOfflineItem("digest", payload);
        showFeedback(fmt(STR.queuedOffline, { count: q.length }), "warn");
        await refreshQueueBox();
      } else if (err && err.code === "UNAUTHORIZED") {
        showFeedback(STR.errAuth, "err");
      } else {
        showFeedback(fmt(STR.errGeneric, { msg: err && err.message ? err.message : String(err) }), "err");
      }
    } finally {
      setBusy(false);
    }
  }

  function openOptions() {
    if (ext.runtime && typeof ext.runtime.openOptionsPage === "function") {
      ext.runtime.openOptionsPage();
    }
  }

  async function init() {
    applyStaticStrings();
    currentSettings = await root.VerstoClient.loadSettings();
    setActionToggleUI(currentSettings.defaultAction);
    $("chkImages").checked = currentSettings.includeImages;
    await refreshQueueBox();

    $("btnOptions").addEventListener("click", openOptions);
    $("btnOpenOptionsFromBanner").addEventListener("click", openOptions);

    for (const segBtn of [$("segQueue"), $("segLibrary")]) {
      segBtn.addEventListener("click", async () => {
        const act = segBtn.dataset.action;
        currentSettings = await root.VerstoClient.saveSettings({ defaultAction: act });
        setActionToggleUI(currentSettings.defaultAction);
      });
    }

    $("chkImages").addEventListener("change", async () => {
      currentSettings = await root.VerstoClient.saveSettings({
        includeImages: Boolean($("chkImages").checked),
      });
    });

    $("btnSendPage").addEventListener("click", () => sendCurrent({ selectionOnly: false, onDuplicate: "copy" }));
    $("btnSendSelection").addEventListener("click", () => sendCurrent({ selectionOnly: true, onDuplicate: "copy" }));
    $("btnDupOverwrite").addEventListener("click", () => sendCurrent({ selectionOnly: false, onDuplicate: "overwrite" }));
    $("btnDupCopy").addEventListener("click", () => sendCurrent({ selectionOnly: false, onDuplicate: "copy" }));
    $("btnDigestToggle").addEventListener("click", openDigestPicker);
    $("btnSendDigest").addEventListener("click", sendDigest);
    $("btnFlushQueue").addEventListener("click", async () => {
      const resp = await root.VerstoExt.sendRuntimeMessage({ type: "FLUSH_QUEUE" });
      if (resp && resp.ok && resp.data) {
        showFeedback(fmt(STR.queueFlushed, resp.data), "ok");
      }
      await refreshQueueBox();
    });

    const tabs = await root.VerstoExt.tabsQuery({ active: true, currentWindow: true });
    activeTab = tabs[0] || null;
    if (activeTab) {
      $("pageTitle").textContent = activeTab.title || activeTab.url || "—";
      $("pageUrl").textContent = activeTab.url || "";
    }

    if (!currentSettings.token) {
      setStatusPill(STR.noToken, "pill-warn");
      $("needTokenBox").classList.remove("hidden");
      return;
    }

    try {
      await root.VerstoClient.checkHealth(currentSettings);
      isOnline = true;
      setStatusPill(STR.online, "pill-ok");
    } catch (err) {
      isOnline = false;
      if (err && err.code === "UNAUTHORIZED") {
        setStatusPill(STR.noToken, "pill-err");
        showFeedback(STR.errAuth, "err");
      } else {
        setStatusPill(STR.offline, "pill-warn");
      }
    }

    if (activeTab && isHttpUrl(activeTab.url)) {
      // Check selection availability quietly
      try {
        cachedCapture = await captureActiveTab(true);
        if (cachedCapture && cachedCapture.has_selection) {
          $("btnSendSelection").classList.remove("hidden");
        }
      } catch (_e) {
        // Ignore capture errors on restricted pages
      }

      // Check duplicate status in Versto URL Library
      if (isOnline) {
        try {
          const chk = await root.VerstoClient.checkUrlExists(currentSettings, activeTab.url);
          if (chk && chk.exists) {
            const existingTitle = (chk.entry && chk.entry.title) || activeTab.title || activeTab.url;
            $("duplicateMeta").textContent = fmt(STR.dupMeta, { title: existingTitle });
            $("duplicateBox").classList.remove("hidden");
          }
        } catch (_e) {
          // Non-fatal
        }
      }
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})(typeof globalThis !== "undefined" ? globalThis : self);
