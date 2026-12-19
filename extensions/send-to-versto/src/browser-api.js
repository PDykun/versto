/**
 * Cross-browser WebExtension API shim (Chrome / Edge / Firefox / Safari MV3).
 */
(function (root) {
  "use strict";

  const ext = typeof root.browser !== "undefined" ? root.browser : root.chrome;

  function storageGet(keys) {
    return new Promise((resolve, reject) => {
      try {
        const res = ext.storage.local.get(keys, (items) => {
          const err = ext.runtime && ext.runtime.lastError;
          if (err) reject(new Error(err.message));
          else resolve(items || {});
        });
        if (res && typeof res.then === "function") {
          res.then(resolve, reject);
        }
      } catch (e) {
        reject(e);
      }
    });
  }

  function storageSet(items) {
    return new Promise((resolve, reject) => {
      try {
        const res = ext.storage.local.set(items, () => {
          const err = ext.runtime && ext.runtime.lastError;
          if (err) reject(new Error(err.message));
          else resolve();
        });
        if (res && typeof res.then === "function") {
          res.then(resolve, reject);
        }
      } catch (e) {
        reject(e);
      }
    });
  }

  function tabsQuery(queryInfo) {
    return new Promise((resolve, reject) => {
      try {
        const res = ext.tabs.query(queryInfo, (tabs) => {
          const err = ext.runtime && ext.runtime.lastError;
          if (err) reject(new Error(err.message));
          else resolve(tabs || []);
        });
        if (res && typeof res.then === "function") {
          res.then(resolve, reject);
        }
      } catch (e) {
        reject(e);
      }
    });
  }

  function executeScript(details) {
    return new Promise((resolve, reject) => {
      try {
        const res = ext.scripting.executeScript(details, (results) => {
          const err = ext.runtime && ext.runtime.lastError;
          if (err) reject(new Error(err.message));
          else resolve(results || []);
        });
        if (res && typeof res.then === "function") {
          res.then(resolve, reject);
        }
      } catch (e) {
        reject(e);
      }
    });
  }

  function requestOptionalPermission(permissions) {
    return new Promise((resolve) => {
      if (!ext.permissions || typeof ext.permissions.request !== "function") {
        resolve(false);
        return;
      }
      try {
        const res = ext.permissions.request({ permissions }, (granted) => {
          resolve(Boolean(granted));
        });
        if (res && typeof res.then === "function") {
          res.then((g) => resolve(Boolean(g)), () => resolve(false));
        }
      } catch (_e) {
        resolve(false);
      }
    });
  }

  function containsPermission(permissions) {
    return new Promise((resolve) => {
      if (!ext.permissions || typeof ext.permissions.contains !== "function") {
        resolve(false);
        return;
      }
      try {
        const res = ext.permissions.contains({ permissions }, (has) => {
          resolve(Boolean(has));
        });
        if (res && typeof res.then === "function") {
          res.then((h) => resolve(Boolean(h)), () => resolve(false));
        }
      } catch (_e) {
        resolve(false);
      }
    });
  }

  function sendRuntimeMessage(message) {
    return new Promise((resolve, reject) => {
      try {
        const res = ext.runtime.sendMessage(message, (reply) => {
          const err = ext.runtime && ext.runtime.lastError;
          if (err) reject(new Error(err.message));
          else resolve(reply);
        });
        if (res && typeof res.then === "function") {
          res.then(resolve, reject);
        }
      } catch (e) {
        reject(e);
      }
    });
  }

  function setBadge(text, color) {
    try {
      if (ext.action && typeof ext.action.setBadgeText === "function") {
        ext.action.setBadgeText({ text: String(text || "") });
      }
      if (color && ext.action && typeof ext.action.setBadgeBackgroundColor === "function") {
        ext.action.setBadgeBackgroundColor({ color });
      }
    } catch (_e) {
      // Badge API may be restricted in some Safari versions.
    }
  }

  root.VerstoExt = {
    raw: ext,
    storageGet,
    storageSet,
    tabsQuery,
    executeScript,
    requestOptionalPermission,
    containsPermission,
    sendRuntimeMessage,
    setBadge,
  };
})(typeof globalThis !== "undefined" ? globalThis : self);
