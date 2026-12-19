/**
 * Versto local HTTP Clipper API client (/clipper/v1/*) + storage.local offline queue.
 */
(function (root) {
  "use strict";

  const DEFAULT_SETTINGS = Object.freeze({
    host: "127.0.0.1",
    port: 8787,
    token: "",
    defaultAction: "library_and_queue",
    includeImages: true,
  });

  const MAX_OFFLINE_QUEUE = 25;
  const MAX_QUEUED_HTML_CHARS = 350000;
  const JOB_POLL_INTERVAL_MS = 250;
  const JOB_POLL_TIMEOUT_MS = 45000;

  function sanitizeHost(host) {
    const clean = String(host || "").trim();
    return clean || DEFAULT_SETTINGS.host;
  }

  function sanitizePort(port) {
    const num = Number.parseInt(String(port || DEFAULT_SETTINGS.port), 10);
    if (!Number.isFinite(num) || num < 1 || num > 65535) {
      return DEFAULT_SETTINGS.port;
    }
    return num;
  }

  function buildBaseUrl(settings) {
    const host = sanitizeHost(settings.host);
    const port = sanitizePort(settings.port);
    return "http://" + host + ":" + String(port) + "/clipper/v1";
  }

  async function loadSettings() {
    const stored = await root.VerstoExt.storageGet(["verstoSettings"]);
    const raw = stored.verstoSettings || {};
    return {
      host: sanitizeHost(raw.host),
      port: sanitizePort(raw.port),
      token: String(raw.token || "").trim(),
      defaultAction: raw.defaultAction === "library" ? "library" : "library_and_queue",
      includeImages: raw.includeImages !== false,
    };
  }

  async function saveSettings(partial) {
    const cur = await loadSettings();
    const next = {
      host: sanitizeHost(partial.host !== undefined ? partial.host : cur.host),
      port: sanitizePort(partial.port !== undefined ? partial.port : cur.port),
      token: String(partial.token !== undefined ? partial.token : cur.token).trim(),
      defaultAction:
        partial.defaultAction !== undefined
          ? partial.defaultAction === "library"
            ? "library"
            : "library_and_queue"
          : cur.defaultAction,
      includeImages:
        partial.includeImages !== undefined ? Boolean(partial.includeImages) : cur.includeImages,
    };
    await root.VerstoExt.storageSet({ verstoSettings: next });
    return next;
  }

  async function apiFetch(settings, path, options) {
    const opts = options || {};
    const url = buildBaseUrl(settings) + path;
    const headers = Object.assign(
      {
        "X-Versto-Clipper-Token": String(settings.token || ""),
      },
      opts.headers || {}
    );
    if (opts.body !== undefined && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json; charset=utf-8";
    }
    let resp;
    try {
      resp = await fetch(url, {
        method: opts.method || "GET",
        headers,
        body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
        cache: "no-store",
      });
    } catch (err) {
      const e = new Error("VERSTO_OFFLINE");
      e.code = "OFFLINE";
      e.cause = err;
      throw e;
    }

    let data = {};
    try {
      data = await resp.json();
    } catch (_e) {
      data = {};
    }

    if (resp.status === 401) {
      const e = new Error(data.error || "Invalid clipper token");
      e.code = "UNAUTHORIZED";
      e.status = 401;
      throw e;
    }
    if (resp.status === 403) {
      const e = new Error(data.error || "Forbidden");
      e.code = "FORBIDDEN";
      e.status = 403;
      throw e;
    }
    if (resp.status === 429) {
      const e = new Error(data.error || "Too many requests");
      e.code = "RATE_LIMITED";
      e.status = 429;
      throw e;
    }
    if (resp.status === 409) {
      return { status: 409, ok: false, data };
    }
    if (!resp.ok) {
      const e = new Error(data.error || "HTTP " + String(resp.status));
      e.code = "HTTP_ERROR";
      e.status = resp.status;
      e.data = data;
      throw e;
    }
    return { status: resp.status, ok: true, data };
  }

  async function checkHealth(settings) {
    const res = await apiFetch(settings, "/health", { method: "GET" });
    return res.data;
  }

  async function checkUrlExists(settings, targetUrl) {
    const q = "?url=" + encodeURIComponent(String(targetUrl || ""));
    const res = await apiFetch(settings, "/check" + q, { method: "GET" });
    return res.data;
  }

  async function pollJob(settings, jobId) {
    const deadline = Date.now() + JOB_POLL_TIMEOUT_MS;
    while (Date.now() < deadline) {
      const res = await apiFetch(settings, "/jobs/" + encodeURIComponent(jobId), {
        method: "GET",
      });
      const snap = res.data || {};
      if (
        snap.status === "done" ||
        snap.status === "duplicate" ||
        snap.status === "error" ||
        snap.status === "cancelled"
      ) {
        return snap;
      }
      await new Promise((r) => setTimeout(r, JOB_POLL_INTERVAL_MS));
    }
    const e = new Error("Timed out waiting for Versto job");
    e.code = "TIMEOUT";
    throw e;
  }

  async function submitClip(settings, payload) {
    const res = await apiFetch(settings, "/clip", {
      method: "POST",
      body: payload,
    });
    if (res.status === 409) {
      return { status: "duplicate", existing: res.data.existing || null, data: res.data };
    }
    const jobId = res.data && res.data.job_id;
    if (!jobId) {
      throw new Error("Versto did not return a job_id");
    }
    return pollJob(settings, jobId);
  }

  async function submitDigest(settings, payload) {
    const res = await apiFetch(settings, "/digest", {
      method: "POST",
      body: payload,
    });
    const jobId = res.data && res.data.job_id;
    if (!jobId) {
      throw new Error("Versto did not return a job_id");
    }
    return pollJob(settings, jobId);
  }

  async function loadOfflineQueue() {
    const stored = await root.VerstoExt.storageGet(["verstoOfflineQueue"]);
    return Array.isArray(stored.verstoOfflineQueue) ? stored.verstoOfflineQueue : [];
  }

  async function saveOfflineQueue(queue) {
    const trimmed = Array.isArray(queue) ? queue.slice(-MAX_OFFLINE_QUEUE) : [];
    await root.VerstoExt.storageSet({ verstoOfflineQueue: trimmed });
    updateQueueBadge(trimmed.length);
    return trimmed;
  }

  function updateQueueBadge(count) {
    if (count > 0) {
      root.VerstoExt.setBadge(String(count), "#D97706");
    } else {
      root.VerstoExt.setBadge("", "#2563EB");
    }
  }

  async function enqueueOfflineItem(kind, payload) {
    const queue = await loadOfflineQueue();
    const compact = Object.assign({}, payload);
    // Keep storage.local footprint bounded: drop oversized HTML/inline_images so Versto fetches by URL later.
    if (compact.inline_images) {
      delete compact.inline_images;
    }
    if (typeof compact.html === "string" && compact.html.length > MAX_QUEUED_HTML_CHARS) {
      delete compact.html;
    }
    if (Array.isArray(compact.items)) {
      compact.items = compact.items.map((it) => {
        const copy = Object.assign({}, it);
        if (typeof copy.html === "string" && copy.html.length > MAX_QUEUED_HTML_CHARS / 4) {
          delete copy.html;
        }
        return copy;
      });
    }
    queue.push({
      id: "q_" + String(Date.now()) + "_" + Math.random().toString(36).slice(2, 8),
      kind: kind === "digest" ? "digest" : "clip",
      payload: compact,
      title: String(compact.title || compact.url || "Article"),
      createdAt: new Date().toISOString(),
    });
    return saveOfflineQueue(queue);
  }

  async function flushOfflineQueue(settings) {
    const cfg = settings || (await loadSettings());
    const queue = await loadOfflineQueue();
    if (!queue.length || !cfg.token) {
      return { sent: 0, remaining: queue.length };
    }
    try {
      await checkHealth(cfg);
    } catch (_e) {
      return { sent: 0, remaining: queue.length };
    }

    const remaining = [];
    let sent = 0;
    for (let i = 0; i < queue.length; i += 1) {
      const item = queue[i];
      try {
        const snap =
          item.kind === "digest"
            ? await submitDigest(cfg, item.payload)
            : await submitClip(cfg, item.payload);
        if (snap.status === "done" || snap.status === "duplicate") {
          sent += 1;
        } else {
          remaining.push(item);
        }
      } catch (err) {
        if (err && err.code === "OFFLINE") {
          remaining.push(item, ...queue.slice(i + 1));
          break;
        }
        remaining.push(item);
      }
    }
    await saveOfflineQueue(remaining);
    return { sent, remaining: remaining.length };
  }

  root.VerstoClient = {
    DEFAULT_SETTINGS,
    buildBaseUrl,
    loadSettings,
    saveSettings,
    checkHealth,
    checkUrlExists,
    submitClip,
    submitDigest,
    loadOfflineQueue,
    saveOfflineQueue,
    enqueueOfflineItem,
    flushOfflineQueue,
    updateQueueBadge,
  };
})(typeof globalThis !== "undefined" ? globalThis : self);
