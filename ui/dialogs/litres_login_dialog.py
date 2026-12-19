"""Модальный диалог браузерной авторизации в Литрес на базе нативного WebView (WKWebView / QtWebEngine)."""

from __future__ import annotations

import json
import sys
import urllib.parse
from typing import Any

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.logger import get_logger
from core.online_libraries import (
    AUTH_WEB_SESSION,
    PROVIDER_LITRES,
    LibrarySourceConfig,
    LitresLibraryProvider,
    OnlineLibraryCredentials,
    extract_discovered_litres_api,
    extract_litres_sid,
    is_litres_cookie_domain,
)
from core.workers import BackgroundTaskWorker, stop_qthread_safely
from ui.dialogs.common import apply_themed_dialog_style

logger = get_logger("litres_login_dialog")

LITRES_LOGIN_START_URL = "https://www.litres.ru/my-books/"
_SAFARI_DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Safari/605.1.15"
)
_POLL_INTERVAL_MS = 1800

# Читающий перехватчик только для URL и безопасных служебных заголовков к api.litres.ru.
# Тела запросов и пароли/cookie никогда не читаются и не сохраняются.
_API_OBSERVER_JS = """
(function() {
  if (window.__fbcApiObserverInstalled) return;
  window.__fbcApiObserverInstalled = true;
  window.__fbcCapturedApi = window.__fbcCapturedApi || [];
  var SAFE_HDRS = {'app-id': 1, 'client-host': 1, 'wishlist-id': 1, 'accept-language': 1};
  function recordReq(method, rawUrl, rawHeaders) {
    try {
      if (!rawUrl) return;
      var u = new URL(String(rawUrl), window.location.href);
      if (u.protocol !== 'https:' || u.hostname !== 'api.litres.ru') return;
      var hdrs = {};
      if (rawHeaders) {
        if (typeof rawHeaders.forEach === 'function') {
          rawHeaders.forEach(function(v, k) {
            var lk = String(k || '').toLowerCase();
            if (SAFE_HDRS[lk] && v) hdrs[lk] = String(v);
          });
        } else if (typeof rawHeaders === 'object') {
          Object.keys(rawHeaders).forEach(function(k) {
            var lk = String(k || '').toLowerCase();
            if (SAFE_HDRS[lk] && rawHeaders[k]) hdrs[lk] = String(rawHeaders[k]);
          });
        }
      }
      var list = window.__fbcCapturedApi;
      if (list.length >= 120) list.shift();
      list.push({
        method: String(method || 'GET').toUpperCase(),
        url: u.toString(),
        headers: hdrs
      });
    } catch (e) {}
  }
  if (typeof window.fetch === 'function') {
    var origFetch = window.fetch;
    window.fetch = function(input, init) {
      try {
        var url = (typeof input === 'string') ? input : (input && input.url ? input.url : '');
        var method = (init && init.method) || (input && input.method) || 'GET';
        var hdrs = (init && init.headers) || (input && input.headers) || null;
        recordReq(method, url, hdrs);
      } catch (e) {}
      return origFetch.apply(this, arguments);
    };
  }
  if (window.XMLHttpRequest && window.XMLHttpRequest.prototype) {
    var origOpen = window.XMLHttpRequest.prototype.open;
    var origSetHdr = window.XMLHttpRequest.prototype.setRequestHeader;
    var origSend = window.XMLHttpRequest.prototype.send;
    window.XMLHttpRequest.prototype.open = function(method, url) {
      this.__fbcMethod = method;
      this.__fbcUrl = url;
      this.__fbcHdrs = {};
      return origOpen.apply(this, arguments);
    };
    window.XMLHttpRequest.prototype.setRequestHeader = function(k, v) {
      try {
        if (this.__fbcHdrs) {
          var lk = String(k || '').toLowerCase();
          if (SAFE_HDRS[lk] && v) this.__fbcHdrs[lk] = String(v);
        }
      } catch (e) {}
      return origSetHdr.apply(this, arguments);
    };
    window.XMLHttpRequest.prototype.send = function() {
      try {
        recordReq(this.__fbcMethod, this.__fbcUrl, this.__fbcHdrs);
      } catch (e) {}
      return origSend.apply(this, arguments);
    };
  }
})();
"""


def _is_allowed_litres_nav_url(raw_url: str) -> bool:
    """Разрешает навигацию во встроенном браузере входа Литрес только по HTTPS или about:blank."""
    text = str(raw_url or "").strip()
    if not text:
        return False
    if text.lower() == "about:blank":
        return True
    parsed = urllib.parse.urlsplit(text)
    return parsed.scheme.lower() == "https" and bool(parsed.netloc)


_MACOS_NAV_DELEGATE_CLS = None


def _get_macos_nav_delegate_class():
    """Лениво создаёт и кэширует PyObjC WKNavigationDelegate с фильтром URL."""
    global _MACOS_NAV_DELEGATE_CLS
    if _MACOS_NAV_DELEGATE_CLS is not None:
        return _MACOS_NAV_DELEGATE_CLS
    from Foundation import NSObject
    from WebKit import WKNavigationActionPolicyAllow, WKNavigationActionPolicyCancel

    class _LitresNavDelegate(NSObject):
        def webView_decidePolicyForNavigationAction_decisionHandler_(self, webview, nav_action, decision_handler):
            try:
                req = nav_action.request() if nav_action is not None else None
                ns_url = req.URL() if req is not None else None
                url_str = str(ns_url.absoluteString() or "") if ns_url is not None else ""
                if _is_allowed_litres_nav_url(url_str):
                    decision_handler(WKNavigationActionPolicyAllow)
                else:
                    logger.warning("Заблокирован переход по небезопасному URL в WKWebView входа Литрес")
                    decision_handler(WKNavigationActionPolicyCancel)
            except Exception:
                decision_handler(WKNavigationActionPolicyCancel)

    _MACOS_NAV_DELEGATE_CLS = _LitresNavDelegate
    return _MACOS_NAV_DELEGATE_CLS


def is_embedded_browser_supported() -> bool:
    """Возвращает True, если в текущей среде доступен встроенный браузер для входа в Литрес."""
    app = QApplication.instance()
    if sys.platform == "darwin":
        if app is None or app.platformName() != "cocoa":
            return False
        try:
            import AppKit  # noqa: F401
            import Foundation  # noqa: F401
            import objc  # noqa: F401
            import WebKit  # noqa: F401

            return True
        except Exception:
            return False

    try:
        from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401

        return True
    except Exception:
        return False


class _MacOSLitresBrowserWidget(QWidget):
    """Изолированный macOS WKWebView с включённым JS и чтением cookie litres.ru."""

    def __init__(self, parent=None):
        app = QApplication.instance()
        if app is None or app.platformName() != "cocoa":
            raise RuntimeError("WKWebView требует Qt platform 'cocoa'")

        import objc
        from AppKit import NSViewHeightSizable, NSViewWidthSizable
        from Foundation import NSURL, NSMakeRect, NSURLRequest
        from WebKit import (
            WKUserContentController,
            WKUserScript,
            WKUserScriptInjectionTimeAtDocumentStart,
            WKWebsiteDataStore,
            WKWebView,
            WKWebViewConfiguration,
        )

        self._objc = objc
        self._NSURL = NSURL
        self._NSURLRequest = NSURLRequest
        self._attached = False
        self._pending_url: str | None = None

        super().__init__(parent)
        from PyQt6.QtCore import Qt

        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)

        cfg = WKWebViewConfiguration.alloc().init()
        self._data_store = WKWebsiteDataStore.nonPersistentDataStore()
        cfg.setWebsiteDataStore_(self._data_store)
        try:
            prefs = cfg.defaultWebpagePreferences()
            if prefs is not None and hasattr(prefs, "setAllowsContentJavaScript_"):
                prefs.setAllowsContentJavaScript_(True)
        except Exception as exc:
            logger.debug("Не удалось включить JS в WKWebView для входа: %s", exc)

        try:
            ucc = WKUserContentController.alloc().init()
            script = WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(
                _API_OBSERVER_JS,
                WKUserScriptInjectionTimeAtDocumentStart,
                False,
            )
            ucc.addUserScript_(script)
            cfg.setUserContentController_(ucc)
        except Exception as exc:
            logger.debug("Не удалось добавить наблюдатель API в WKWebView: %s", exc)

        self._wk_view = WKWebView.alloc().initWithFrame_configuration_(
            NSMakeRect(0, 0, max(320, self.width()), max(240, self.height())),
            cfg,
        )
        try:
            self._nav_delegate = _get_macos_nav_delegate_class().alloc().init()
            self._wk_view.setNavigationDelegate_(self._nav_delegate)
        except Exception as exc:
            self._nav_delegate = None
            logger.debug("Не удалось назначить WKNavigationDelegate для входа Литрес: %s", exc)
        try:
            self._wk_view.setCustomUserAgent_(_SAFARI_DESKTOP_UA)
        except Exception as exc:
            logger.debug("Не удалось установить User-Agent в WKWebView Литрес: %s", exc)
        self._wk_view.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)

    def _get_host_nsview(self):
        wid = int(self.winId())
        if wid <= 0x10000:
            return None
        return self._objc.objc_object(c_void_p=wid)

    def _attach_to_native_host(self) -> None:
        if self._attached or getattr(self, "_wk_view", None) is None:
            return
        try:
            host_view = self._get_host_nsview()
            if host_view is None:
                return
            host_view.addSubview_(self._wk_view)
            self._wk_view.setFrame_(host_view.bounds())
            self._attached = True
        except Exception as exc:
            logger.warning("Не удалось прикрепить WKWebView входа к NSView: %s", exc)

    def _sync_frame(self) -> None:
        if not self._attached or getattr(self, "_wk_view", None) is None:
            return
        try:
            host_view = self._get_host_nsview()
            if host_view is not None:
                self._wk_view.setFrame_(host_view.bounds())
        except Exception as exc:
            logger.debug("Не удалось синхронизировать frame WKWebView Литрес: %s", exc)

    def detach_native_view(self) -> None:
        wk_view = getattr(self, "_wk_view", None)
        if wk_view is not None:
            try:
                wk_view.stopLoading()
            except Exception as exc:
                logger.debug("Не удалось остановить загрузку WKWebView Литрес: %s", exc)
            try:
                wk_view.setNavigationDelegate_(None)
            except Exception as exc:
                logger.debug("Не удалось сбросить WKNavigationDelegate Литрес: %s", exc)
            try:
                cfg = wk_view.configuration()
                ucc = cfg.userContentController() if cfg is not None else None
                if ucc is not None and hasattr(ucc, "removeAllUserScripts"):
                    ucc.removeAllUserScripts()
            except Exception as exc:
                logger.debug("Не удалось очистить user scripts WKWebView Литрес: %s", exc)
            try:
                wk_view.removeFromSuperview()
            except Exception as exc:
                logger.debug("Не удалось отсоединить WKWebView Литрес от superview: %s", exc)
        self._attached = False
        self._wk_view = None
        self._nav_delegate = None
        self._data_store = None

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if getattr(self, "_wk_view", None) is None:
            return
        self._attach_to_native_host()
        self._sync_frame()
        if self._pending_url:
            url = self._pending_url
            self._pending_url = None
            self.load_url(url)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_frame()

    def closeEvent(self, event) -> None:
        self.detach_native_view()
        super().closeEvent(event)

    def load_url(self, url: str) -> None:
        if getattr(self, "_wk_view", None) is None:
            return
        if not _is_allowed_litres_nav_url(url):
            logger.warning("Заблокирован переход по небезопасному URL в WKWebView входа Литрес")
            return
        if not self._attached:
            self._attach_to_native_host()
        if not self._attached:
            self._pending_url = url
            return
        nsurl = self._NSURL.URLWithString_(url)
        if nsurl is not None:
            req = self._NSURLRequest.requestWithURL_(nsurl)
            self._wk_view.loadRequest_(req)

    def fetch_litres_cookies(self, callback) -> None:
        """Асинхронно считывает cookie строго для доменов *.litres.ru (включая HttpOnly)."""
        data_store = getattr(self, "_data_store", None)
        if data_store is None:
            callback({})
            return
        try:
            store = data_store.httpCookieStore()
        except Exception:
            callback({})
            return

        def _done(cookies_arr) -> None:
            result: dict[str, str] = {}
            try:
                for ck in cookies_arr or ():
                    domain = str(ck.domain() or "")
                    if not is_litres_cookie_domain(domain):
                        continue
                    name = str(ck.name() or "").strip()
                    val = str(ck.value() or "").strip()
                    if name and val:
                        result[name] = val
            except Exception as exc:
                logger.debug("Ошибка чтения cookie из WKHTTPCookieStore: %s", exc)
            callback(result)

        store.getAllCookies_(_done)

    def fetch_captured_api(self, callback) -> None:
        """Считывает список перехваченных URL/заголовков запросов к api.litres.ru."""
        wk_view = getattr(self, "_wk_view", None)
        if not self._attached or wk_view is None:
            callback([])
            return

        def _done(res, _err) -> None:
            parsed: list[dict[str, Any]] = []
            try:
                if isinstance(res, str) and res.strip():
                    data = json.loads(res)
                    if isinstance(data, list):
                        parsed = [x for x in data if isinstance(x, dict)]
            except Exception as exc:
                logger.debug("Не удалось разобрать перехваченные API-запросы WKWebView: %s", exc)
            callback(parsed)

        try:
            wk_view.evaluateJavaScript_completionHandler_(
                "JSON.stringify(window.__fbcCapturedApi || [])",
                _done,
            )
        except Exception:
            callback([])


class _QtWebEngineLitresBrowserWidget(QWidget):
    """Опциональный виджет браузерного входа на базе PyQt6-WebEngine (Windows/Linux)."""

    def __init__(self, parent=None):
        from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript
        from PyQt6.QtWebEngineWidgets import QWebEngineView

        super().__init__(parent)
        self._detached = False
        self._cookies: dict[str, str] = {}
        self._profile = QWebEngineProfile(None)
        self._cookie_store = self._profile.cookieStore()
        self._cookie_store.cookieAdded.connect(self._on_cookie_added)

        script = QWebEngineScript()
        script.setName("fbc_litres_api_observer")
        script.setSourceCode(_API_OBSERVER_JS)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setRunsOnSubFrames(True)
        self._profile.scripts().insert(script)

        class _RestrictedLitresWebEnginePage(QWebEnginePage):
            def acceptNavigationRequest(self, url, nav_type, is_main_frame):
                if not _is_allowed_litres_nav_url(url.toString()):
                    logger.warning("Заблокирован переход по небезопасному URL в QtWebEngine входа Литрес")
                    return False
                return super().acceptNavigationRequest(url, nav_type, is_main_frame)

        self._view = QWebEngineView(self)
        self._page = _RestrictedLitresWebEnginePage(self._profile, self._view)
        self._view.setPage(self._page)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._view)

    def _on_cookie_added(self, cookie) -> None:
        if getattr(self, "_detached", False):
            return
        try:
            domain = bytes(cookie.domain().encode("utf-8", errors="ignore")).decode("utf-8", errors="ignore")
            if not is_litres_cookie_domain(domain):
                return
            name = bytes(cookie.name()).decode("utf-8", errors="ignore").strip()
            val = bytes(cookie.value()).decode("utf-8", errors="ignore").strip()
            if name and val:
                self._cookies[name] = val
        except Exception as exc:
            logger.debug("Ошибка обработки cookie QtWebEngine Литрес: %s", exc)

    def detach_native_view(self) -> None:
        if getattr(self, "_detached", False):
            return
        self._detached = True
        cookie_store = getattr(self, "_cookie_store", None)
        if cookie_store is not None:
            try:
                cookie_store.cookieAdded.disconnect(self._on_cookie_added)
            except Exception as exc:
                logger.debug("Ошибка отключения cookieAdded QtWebEngine: %s", exc)
        view = getattr(self, "_view", None)
        page = getattr(self, "_page", None)
        profile = getattr(self, "_profile", None)
        if view is not None:
            try:
                view.stop()
            except Exception as exc:
                logger.debug("Ошибка остановки QtWebEngineView Литрес: %s", exc)
            try:
                view.setPage(None)
            except Exception as exc:
                logger.debug("Ошибка сброса страницы QtWebEngineView Литрес: %s", exc)
        if page is not None:
            try:
                page.deleteLater()
            except Exception as exc:
                logger.debug("Ошибка deleteLater QWebEnginePage Литрес: %s", exc)
        if view is not None:
            try:
                view.deleteLater()
            except Exception as exc:
                logger.debug("Ошибка deleteLater QWebEngineView Литрес: %s", exc)
        if profile is not None:
            try:
                profile.deleteLater()
            except Exception as exc:
                logger.debug("Ошибка deleteLater QWebEngineProfile Литрес: %s", exc)
        self._page = None
        self._view = None
        self._cookie_store = None
        self._profile = None

    def closeEvent(self, event) -> None:
        self.detach_native_view()
        super().closeEvent(event)

    def load_url(self, url: str) -> None:
        if getattr(self, "_detached", False) or getattr(self, "_view", None) is None:
            return
        if not _is_allowed_litres_nav_url(url):
            logger.warning("Заблокирован переход по небезопасному URL в QtWebEngine входа Литрес")
            return
        self._view.setUrl(QUrl(url))

    def fetch_litres_cookies(self, callback) -> None:
        if getattr(self, "_detached", False):
            callback({})
            return
        callback(dict(self._cookies))

    def fetch_captured_api(self, callback) -> None:
        if getattr(self, "_detached", False) or getattr(self, "_page", None) is None:
            callback([])
            return

        def _done(res) -> None:
            if getattr(self, "_detached", False):
                return
            parsed: list[dict[str, Any]] = []
            try:
                if isinstance(res, str) and res.strip():
                    data = json.loads(res)
                    if isinstance(data, list):
                        parsed = [x for x in data if isinstance(x, dict)]
            except Exception as exc:
                logger.debug("Не удалось разобрать перехваченные API-запросы QtWebEngine: %s", exc)
            callback(parsed)

        try:
            self._page.runJavaScript("JSON.stringify(window.__fbcCapturedApi || [])", _done)
        except Exception:
            callback([])


class _MemoryOnlyCredentials(OnlineLibraryCredentials):
    """Временное in-memory хранилище сессии на время проверки внутри LitresLoginDialog."""

    def __init__(self) -> None:
        self._store: dict[str, str] = {}
        super().__init__(
            saver_fn=self._save,
            loader_fn=self._load,
            availability_fn=lambda: True,
        )

    def _save(self, account: str, secret: str) -> bool:
        if not secret:
            self._store.pop(account, None)
        else:
            self._store[account] = secret
        return True

    def _load(self, account: str) -> str:
        return self._store.get(account, "")


class LitresLoginDialog(QDialog):
    """Модальное окно встроенного браузера для авторизации в учётной записи Литрес."""

    def __init__(self, parent=None, *, start_url: str = LITRES_LOGIN_START_URL):
        super().__init__(parent)
        self._start_url = str(start_url or LITRES_LOGIN_START_URL).strip() or LITRES_LOGIN_START_URL
        self._browser = self._create_browser_widget()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(_POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._poll_session)

        self._check_worker: BackgroundTaskWorker | None = None
        self._last_checked_sid: str = ""
        self._seen_api_urls: set[str] = set()
        self._captured_requests: list[dict[str, Any]] = []
        self._closing = False

        self.result_sid: str = ""
        self.result_cookies: dict[str, str] = {}
        self.result_user_name: str = ""
        self.result_extra_headers: dict[str, str] = {}
        self.result_catalog_endpoint: str = ""
        self.result_session_payload: dict[str, Any] | None = None

        self.setWindowTitle(tr("online_lib.dlg_litres_login_title"))
        self.resize(980, 720)
        self.setMinimumSize(720, 520)
        self.setModal(True)

        self._build_ui()
        apply_themed_dialog_style(self, parent)

        self._browser.load_url(self._start_url)
        self._poll_timer.start()

    def _create_browser_widget(self):
        if sys.platform == "darwin":
            return _MacOSLitresBrowserWidget(self)
        return _QtWebEngineLitresBrowserWidget(self)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(8)

        self.status_lbl = QLabel(tr("online_lib.litres_login_hint"))
        self.status_lbl.setObjectName("RowDesc")
        self.status_lbl.setWordWrap(True)
        bar.addWidget(self.status_lbl, 1)

        self.btn_my_books = QPushButton(tr("online_lib.btn_litres_my_books"))
        self.btn_my_books.setProperty("variant", "secondary")
        self.btn_my_books.clicked.connect(lambda: self._browser.load_url(LITRES_LOGIN_START_URL))
        bar.addWidget(self.btn_my_books)

        self.btn_check = QPushButton(tr("online_lib.btn_litres_check_login"))
        self.btn_check.setProperty("variant", "primary")
        self.btn_check.clicked.connect(lambda: self._poll_session(force=True))
        bar.addWidget(self.btn_check)

        self.btn_cancel = QPushButton(tr("common.cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        bar.addWidget(self.btn_cancel)

        root.addLayout(bar)
        root.addWidget(self._browser, 1)

    def _set_status(self, text: str, status: str = "") -> None:
        self.status_lbl.setText(text)
        self.status_lbl.setProperty("status", status)
        st = self.status_lbl.style()
        if st is not None:
            st.unpolish(self.status_lbl)
            st.polish(self.status_lbl)

    def _record_captured_api(self, items: list[dict[str, Any]]) -> None:
        if not items:
            return
        self._captured_requests = list(items)
        for item in items:
            raw_url = str(item.get("url") or "").strip()
            if not raw_url:
                continue
            parsed = urllib.parse.urlsplit(raw_url)
            sig = f"{item.get('method', 'GET')} {parsed.scheme}://{parsed.netloc}{parsed.path}"
            if sig not in self._seen_api_urls:
                self._seen_api_urls.add(sig)
                logger.info("LitRes WebView API: %s", sig)

    def _poll_session(self, *, force: bool = False) -> None:
        if self._closing:
            return
        if self._check_worker is not None and self._check_worker.isRunning():
            return

        def _on_api(api_items: list[dict[str, Any]]) -> None:
            if self._closing:
                return
            self._record_captured_api(api_items)
            self._browser.fetch_litres_cookies(lambda cookies: self._on_cookies_fetched(cookies, force=force))

        self._browser.fetch_captured_api(_on_api)

    def _on_cookies_fetched(self, cookies: dict[str, str], *, force: bool = False) -> None:
        if self._closing:
            return
        sid = extract_litres_sid(cookies)
        if not sid:
            if force:
                self._set_status(tr("online_lib.litres_login_guest"), "info")
            return
        if not force and sid == self._last_checked_sid:
            return

        self._last_checked_sid = sid
        self._set_status(tr("online_lib.litres_login_checking"), "info")
        self.btn_check.setEnabled(False)

        catalog_url, extra_headers = extract_discovered_litres_api(self._captured_requests)
        cookies_copy = dict(cookies)

        def _verify():
            src = LibrarySourceConfig(
                source_id="litres_login_probe",
                provider_type=PROVIDER_LITRES,
                name="LitRes",
                url="https://www.litres.ru",
                auth_type=AUTH_WEB_SESSION,
            )
            creds = _MemoryOnlyCredentials()
            provider = LitresLibraryProvider(src, credentials=creds)
            provider.save_web_session(
                cookies_copy,
                sid=sid,
                extra_headers=extra_headers,
                catalog_endpoint=catalog_url,
            )
            ok, msg = provider.check_session()
            return ok, msg, sid, cookies_copy, extra_headers, catalog_url

        worker = BackgroundTaskWorker(_verify, parent=self)
        self._check_worker = worker
        worker.finished_task.connect(self._on_verify_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_verify_finished(self, res, err) -> None:
        self._check_worker = None
        if self._closing:
            return
        self.btn_check.setEnabled(True)
        if err is not None:
            self._set_status(tr("online_lib.test_fail", error=str(err)), "err")
            return
        ok, msg, sid, cookies, extra_headers, catalog_url = res
        if not ok:
            self._set_status(tr("online_lib.litres_login_guest"), "info")
            return

        # Авторизация подтверждена: сохраняем результаты и закрываем окно
        self._poll_timer.stop()
        # Подхватываем любые дополнительные эндпоинты, перехваченные за время проверки
        latest_cat, latest_hdrs = extract_discovered_litres_api(self._captured_requests)
        final_cat = latest_cat or catalog_url
        final_hdrs = dict(extra_headers)
        final_hdrs.update(latest_hdrs)

        self.result_sid = sid
        self.result_cookies = dict(cookies)
        self.result_user_name = str(msg or "").strip()
        self.result_extra_headers = final_hdrs
        self.result_catalog_endpoint = final_cat
        self.result_session_payload = {
            "sid": self.result_sid,
            "cookies": self.result_cookies,
            "user_name": self.result_user_name,
            "extra_headers": self.result_extra_headers,
            "catalog_endpoint": self.result_catalog_endpoint,
        }
        self._set_status(tr("online_lib.litres_login_ok", user=self.result_user_name or "OK"), "ok")
        self._cleanup()
        self.accept()

    def _cleanup(self) -> None:
        self._closing = True
        if self._poll_timer.isActive():
            self._poll_timer.stop()
        if self._check_worker is not None:
            stop_qthread_safely(self._check_worker, timeout_ms=1500)
            self._check_worker = None
        if self._browser is not None and hasattr(self._browser, "detach_native_view"):
            self._browser.detach_native_view()

    def closeEvent(self, event) -> None:
        self._cleanup()
        super().closeEvent(event)

    def reject(self) -> None:
        self._cleanup()
        super().reject()
