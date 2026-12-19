/**
 * MV3 Background Service Worker (Chrome / Edge / Safari) and Event Script (Firefox).
 */
if (typeof importScripts === "function") {
  importScripts("browser-api.js", "client.js");
}

(function (root) {
  "use strict";

  const ext = root.VerstoExt.raw;
  const ALARM_FLUSH_QUEUE = "versto_flush_offline_queue";
  const CTX_SEND_PAGE = "versto_send_page";
  const CTX_SEND_SELECTION = "versto_send_selection";

  function isRussianLocale() {
    const lang = (ext.i18n && typeof ext.i18n.getUILanguage === "function"
      ? ext.i18n.getUILanguage()
      : navigator.language || "en"
    ).toLowerCase();
    return lang.startsWith("ru");
  }

  function setupContextMenus() {
    if (!ext.contextMenus) return;
    const ru = isRussianLocale();
    try {
      ext.contextMenus.removeAll(() => {
        ext.contextMenus.create({
          id: CTX_SEND_PAGE,
          title: ru ? "Отправить страницу в Versto" : "Send page to Versto",
          contexts: ["page"],
        });
        ext.contextMenus.create({
          id: CTX_SEND_SELECTION,
          title: ru ? "Отправить выделенное в Versto" : "Send selection to Versto",
          contexts: ["selection"],
        });
      });
    } catch (_e) {
      // Ignore if contextMenus is unavailable in restricted contexts.
    }
  }

  function setupQueueAlarm() {
    if (!ext.alarms) return;
    try {
      ext.alarms.create(ALARM_FLUSH_QUEUE, { periodInMinutes: 2 });
    } catch (_e) {
      // Ignore alarm restrictions.
    }
  }

  async function captureTab(tabId, opts) {
    await root.VerstoExt.executeScript({
      target: { tabId },
      files: ["src/capture.js"],
    });
    const results = await root.VerstoExt.executeScript({
      target: { tabId },
      func: (options) => {
        if (typeof window.__verstoCapturePage === "function") {
          return window.__verstoCapturePage(options);
        }
        return null;
      },
      args: [opts || {}],
    });
    return results && results[0] ? results[0].result : null;
  }

  async function clipFromContextMenu(tab, selectionOnly) {
    if (!tab || !tab.id) return;
    const settings = await root.VerstoClient.loadSettings();
    if (!settings.token) {
      if (ext.runtime && typeof ext.runtime.openOptionsPage === "function") {
        ext.runtime.openOptionsPage();
      }
      return;
    }
    const captured = await captureTab(tab.id, {
      selectionOnly: Boolean(selectionOnly),
      includeImages: settings.includeImages,
    });
    if (!captured) return;

    const payload = {
      url: captured.url || tab.url || "",
      title: captured.title || tab.title || "",
      action: settings.defaultAction,
      include_images: settings.includeImages,
      on_duplicate: "copy",
    };
    if (selectionOnly && captured.selection_html) {
      payload.selection_html = captured.selection_html;
    } else {
      payload.html = captured.html;
      if (settings.includeImages && captured.inline_images) {
        payload.inline_images = captured.inline_images;
      }
    }

    try {
      const snap = await root.VerstoClient.submitClip(settings, payload);
      if (snap.status === "done") {
        root.VerstoExt.setBadge("✓", "#16A34A");
        setTimeout(async () => {
          const q = await root.VerstoClient.loadOfflineQueue();
          root.VerstoClient.updateQueueBadge(q.length);
        }, 2500);
      }
    } catch (err) {
      if (err && err.code === "OFFLINE") {
        await root.VerstoClient.enqueueOfflineItem("clip", payload);
      } else {
        root.VerstoExt.setBadge("!", "#DC2626");
      }
    }
  }

  if (ext.runtime && ext.runtime.onInstalled) {
    ext.runtime.onInstalled.addListener(() => {
      setupContextMenus();
      setupQueueAlarm();
    });
  }

  if (ext.runtime && ext.runtime.onStartup) {
    ext.runtime.onStartup.addListener(async () => {
      setupQueueAlarm();
      const q = await root.VerstoClient.loadOfflineQueue();
      root.VerstoClient.updateQueueBadge(q.length);
      await root.VerstoClient.flushOfflineQueue();
    });
  }

  if (ext.contextMenus && ext.contextMenus.onClicked) {
    ext.contextMenus.onClicked.addListener((info, tab) => {
      if (info.menuItemId === CTX_SEND_PAGE) {
        clipFromContextMenu(tab, false);
      } else if (info.menuItemId === CTX_SEND_SELECTION) {
        clipFromContextMenu(tab, true);
      }
    });
  }

  if (ext.alarms && ext.alarms.onAlarm) {
    ext.alarms.onAlarm.addListener((alarm) => {
      if (alarm && alarm.name === ALARM_FLUSH_QUEUE) {
        root.VerstoClient.flushOfflineQueue();
      }
    });
  }

  if (ext.runtime && ext.runtime.onMessage) {
    ext.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (!msg || typeof msg !== "object") return false;
      if (msg.type === "CAPTURE_TAB") {
        captureTab(msg.tabId, msg.options)
          .then((data) => sendResponse({ ok: true, data }))
          .catch((err) => sendResponse({ ok: false, error: String(err && err.message ? err.message : err) }));
        return true;
      }
      if (msg.type === "FLUSH_QUEUE") {
        root.VerstoClient.flushOfflineQueue()
          .then((res) => sendResponse({ ok: true, data: res }))
          .catch((err) => sendResponse({ ok: false, error: String(err && err.message ? err.message : err) }));
        return true;
      }
      return false;
    });
  }
})(typeof globalThis !== "undefined" ? globalThis : self);
