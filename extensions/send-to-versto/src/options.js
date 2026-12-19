/**
 * Send to Versto — Options page controller (RU/EN).
 */
(function (root) {
  "use strict";

  const RU = String(navigator.language || "en").toLowerCase().startsWith("ru");

  const STR = RU
    ? {
        title: "Send to Versto — Настройки",
        lblHost: "Хост Versto",
        lblPort: "Порт",
        lblToken: "Токен доступа (X-Versto-Clipper-Token)",
        tokenHint: "Скопируйте токен в Versto: Настройки → Доставка → Браузерное расширение (Send to Versto).",
        lblAction: "Действие по умолчанию",
        actQueue: "Библиотека + очередь конвертера",
        actLibrary: "Только Библиотека URL",
        lblImages: "Встраивать иллюстрации по умолчанию",
        btnSave: "Сохранить",
        btnTest: "Проверить связь",
        btnClearQueue: "Очистить офлайн-очередь",
        saved: "Настройки сохранены.",
        testOk: "Подключение успешно: {app} v{version} (режим: {mode}).",
        testOffline: "Не удалось подключиться к Versto. Убедитесь, что Versto запущен и веб-клиппер включён.",
        testAuth: "Токен отклонён (401). Скопируйте актуальный токен из Настроек Versto.",
        queueCleared: "Офлайн-очередь очищена.",
      }
    : {
        title: "Send to Versto — Settings",
        lblHost: "Versto Host",
        lblPort: "Port",
        lblToken: "Access Token (X-Versto-Clipper-Token)",
        tokenHint: "Copy the token from Versto: Settings → Delivery → Browser Extension (Send to Versto).",
        lblAction: "Default Action",
        actQueue: "Library + Converter Queue",
        actLibrary: "URL Library Only",
        lblImages: "Include images by default",
        btnSave: "Save",
        btnTest: "Test Connection",
        btnClearQueue: "Clear Offline Queue",
        saved: "Settings saved.",
        testOk: "Connected: {app} v{version} (mode: {mode}).",
        testOffline: "Could not reach Versto. Make sure Versto is running and Web Clipper is enabled.",
        testAuth: "Token rejected (401). Copy the current token from Versto Settings.",
        queueCleared: "Offline queue cleared.",
      };

  function $(id) {
    return document.getElementById(id);
  }

  function showMsg(text, kind) {
    const el = $("optFeedback");
    el.textContent = text;
    el.className = "feedback " + (kind || "ok");
    el.classList.remove("hidden");
  }

  async function readFormAndSave() {
    return root.VerstoClient.saveSettings({
      host: $("inpHost").value.trim(),
      port: $("inpPort").value.trim(),
      token: $("inpToken").value.trim(),
      defaultAction: $("selAction").value,
      includeImages: Boolean($("chkDefaultImages").checked),
    });
  }

  async function init() {
    $("optTitle").textContent = STR.title;
    $("lblHost").textContent = STR.lblHost;
    $("lblPort").textContent = STR.lblPort;
    $("lblToken").textContent = STR.lblToken;
    $("tokenHint").textContent = STR.tokenHint;
    $("lblDefaultAction").textContent = STR.lblAction;
    $("optActQueue").textContent = STR.actQueue;
    $("optActLibrary").textContent = STR.actLibrary;
    $("lblDefaultImages").textContent = STR.lblImages;
    $("btnSave").textContent = STR.btnSave;
    $("btnTest").textContent = STR.btnTest;
    $("btnClearQueue").textContent = STR.btnClearQueue;

    const cfg = await root.VerstoClient.loadSettings();
    $("inpHost").value = cfg.host;
    $("inpPort").value = String(cfg.port);
    $("inpToken").value = cfg.token;
    $("selAction").value = cfg.defaultAction;
    $("chkDefaultImages").checked = cfg.includeImages;

    $("btnSave").addEventListener("click", async () => {
      await readFormAndSave();
      showMsg(STR.saved, "ok");
    });

    $("btnTest").addEventListener("click", async () => {
      const next = await readFormAndSave();
      try {
        const info = await root.VerstoClient.checkHealth(next);
        const msg = STR.testOk
          .replace("{app}", info.app || "Versto")
          .replace("{version}", info.version || "")
          .replace("{mode}", info.bind_mode || "loopback_only");
        showMsg(msg, "ok");
      } catch (err) {
        if (err && err.code === "UNAUTHORIZED") {
          showMsg(STR.testAuth, "err");
        } else {
          showMsg(STR.testOffline, "warn");
        }
      }
    });

    $("btnClearQueue").addEventListener("click", async () => {
      await root.VerstoClient.saveOfflineQueue([]);
      showMsg(STR.queueCleared, "ok");
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})(typeof globalThis !== "undefined" ? globalThis : self);
