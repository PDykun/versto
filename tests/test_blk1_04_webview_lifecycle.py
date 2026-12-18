"""Regression tests for BLK1-04 (LEAK-003, LEAK-004): WKWebView delegate weakref & QtWebEngine teardown order."""

from __future__ import annotations

import gc
import sys
import types
import unittest
import weakref
from unittest import mock

from PyQt6.QtWidgets import QApplication, QWidget

import ui.native_webview as nw
from ui.dialogs.litres_login_dialog import _QtWebEngineLitresBrowserWidget


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class TestWebViewLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _ensure_qapp()

    def test_macos_wkwebview_delegate_class_cached_weakref_and_detach(self) -> None:
        calls: list[str] = []

        class _FakeNSObject:
            @classmethod
            def alloc(cls):
                return cls()

            def init(self):
                return self

        class _FakePrefs:
            def setAllowsContentJavaScript_(self, flag):
                self.js = flag

        class _FakeCfg:
            @classmethod
            def alloc(cls):
                return cls()

            def init(self):
                return self

            def setWebsiteDataStore_(self, _store):
                pass

            def defaultWebpagePreferences(self):
                return _FakePrefs()

        class _FakeWKWebView:
            def __init__(self):
                self.delegate = None

            @classmethod
            def alloc(cls):
                return cls()

            def initWithFrame_configuration_(self, _frame, _cfg):
                return self

            def setAutoresizingMask_(self, _mask):
                pass

            def setNavigationDelegate_(self, delegate):
                self.delegate = delegate
                calls.append(f"setNavigationDelegate:{delegate is not None}")

            def stopLoading(self):
                calls.append("stopLoading")

            def removeFromSuperview(self):
                calls.append("removeFromSuperview")

        fake_objc = types.ModuleType("objc")
        fake_appkit = types.ModuleType("AppKit")
        fake_appkit.NSViewHeightSizable = 1
        fake_appkit.NSViewWidthSizable = 2
        fake_foundation = types.ModuleType("Foundation")
        fake_foundation.NSObject = _FakeNSObject
        fake_foundation.NSURL = object
        fake_foundation.NSMakeRect = lambda x, y, w, h: (x, y, w, h)
        fake_webkit = types.ModuleType("WebKit")
        fake_webkit.WKNavigationActionPolicyAllow = 1
        fake_webkit.WKNavigationActionPolicyCancel = 0
        fake_webkit.WKWebsiteDataStore = types.SimpleNamespace(nonPersistentDataStore=lambda: object())
        fake_webkit.WKWebView = _FakeWKWebView
        fake_webkit.WKWebViewConfiguration = _FakeCfg

        prev_cls = nw._PREVIEW_WK_DELEGATE_CLS
        nw._PREVIEW_WK_DELEGATE_CLS = None
        try:
            with (
                mock.patch.dict(
                    sys.modules,
                    {
                        "objc": fake_objc,
                        "AppKit": fake_appkit,
                        "Foundation": fake_foundation,
                        "WebKit": fake_webkit,
                    },
                ),
                mock.patch.object(self._app, "platformName", return_value="cocoa"),
            ):
                w1 = nw.MacOSWKWebViewWidget()
                cls1 = type(w1._nav_delegate)
                w2 = nw.MacOSWKWebViewWidget()
                cls2 = type(w2._nav_delegate)

                self.assertIs(cls1, cls2)

                # Hold a strong ref to the delegate, then detach & drop w1 -> weakref must die.
                dangling_delegate = w1._nav_delegate
                w1._attached = True
                w1_ref = weakref.ref(w1)
                w1._detach_native_view()
                self.assertIn("stopLoading", calls)
                self.assertIn("setNavigationDelegate:False", calls)
                self.assertIn("removeFromSuperview", calls)
                self.assertIsNone(w1._nav_delegate)
                self.assertIsNone(w1._wk_view)

                w1.deleteLater()
                del w1
                self._app.processEvents()
                gc.collect()
                self.assertIsNone(w1_ref())

                # Delegate invoked after widget GC must cancel navigation safely.
                decisions: list[int] = []
                dangling_delegate.webView_decidePolicyForNavigationAction_decisionHandler_(
                    None, None, decisions.append
                )
                self.assertEqual(decisions, [0])

                w2._detach_native_view()
                w2.deleteLater()
                self._app.processEvents()
        finally:
            nw._PREVIEW_WK_DELEGATE_CLS = prev_cls

    def _make_fake_webengine_modules(self, events: list[str], js_callbacks: list):
        class _FakeSignal:
            def __init__(self):
                self._slots = []

            def connect(self, fn):
                self._slots.append(fn)

            def disconnect(self, fn):
                events.append("cookieAdded.disconnect")
                if fn in self._slots:
                    self._slots.remove(fn)

        class _FakeCookieStore:
            def __init__(self):
                self.cookieAdded = _FakeSignal()

        class _FakeProfile:
            def __init__(self, parent=None):
                self.parent_arg = parent
                self._store = _FakeCookieStore()

            def cookieStore(self):
                return self._store

            def scripts(self):
                return types.SimpleNamespace(insert=lambda _s: None)

            def setUrlRequestInterceptor(self, interceptor):
                events.append(f"profile.setUrlRequestInterceptor:{interceptor is not None}")

            def deleteLater(self):
                events.append("profile.deleteLater")

        class _FakeSettings:
            def setAttribute(self, *_args):
                pass

        class _FakePage:
            def __init__(self, profile, parent=None):
                self.profile = profile
                self.parent_arg = parent

            def settings(self):
                return _FakeSettings()

            def runJavaScript(self, _code, cb):
                js_callbacks.append(cb)

            def deleteLater(self):
                events.append("page.deleteLater")

        class _FakeView(QWidget):
            def __init__(self, parent=None):
                super().__init__(parent)
                self._page = None

            def setPage(self, page):
                self._page = page
                events.append(f"view.setPage:{page is not None}")

            def stop(self):
                events.append("view.stop")

            def setUrl(self, _url):
                pass

            def setHtml(self, _html):
                pass

            def deleteLater(self):
                events.append("view.deleteLater")
                super().deleteLater()

        class _FakeScript:
            InjectionPoint = types.SimpleNamespace(DocumentCreation=1)

            def setName(self, _n):
                pass

            def setSourceCode(self, _s):
                pass

            def setInjectionPoint(self, _p):
                pass

            def setRunsOnSubFrames(self, _b):
                pass

        class _FakeInterceptor:
            def __init__(self, _parent=None):
                pass

        fake_core = types.ModuleType("PyQt6.QtWebEngineCore")
        fake_core.QWebEnginePage = _FakePage
        fake_core.QWebEngineProfile = _FakeProfile
        fake_core.QWebEngineScript = _FakeScript
        fake_core.QWebEngineUrlRequestInterceptor = _FakeInterceptor
        fake_core.QWebEngineSettings = types.SimpleNamespace(
            WebAttribute=types.SimpleNamespace(
                LocalContentCanAccessFileUrls=1,
                LocalContentCanAccessRemoteUrls=2,
                JavascriptEnabled=3,
            )
        )
        fake_widgets = types.ModuleType("PyQt6.QtWebEngineWidgets")
        fake_widgets.QWebEngineView = _FakeView
        return fake_core, fake_widgets

    def test_qtwebengine_preview_widget_teardown_order(self) -> None:
        events: list[str] = []
        fake_core, fake_widgets = self._make_fake_webengine_modules(events, [])
        with mock.patch.dict(
            sys.modules,
            {
                "PyQt6.QtWebEngineCore": fake_core,
                "PyQt6.QtWebEngineWidgets": fake_widgets,
            },
        ):
            w = nw.QtWebEnginePreviewWidget()
            self.assertIsNone(w._profile.parent_arg)
            events.clear()
            w._detach_native_view()
            self.assertEqual(
                events,
                [
                    "view.stop",
                    "view.setPage:False",
                    "page.deleteLater",
                    "view.deleteLater",
                    "profile.setUrlRequestInterceptor:False",
                    "profile.deleteLater",
                ],
            )
            w.deleteLater()
            self._app.processEvents()

    def test_qtwebengine_litres_widget_teardown_order_and_late_callbacks(self) -> None:
        events: list[str] = []
        js_callbacks: list = []
        fake_core, fake_widgets = self._make_fake_webengine_modules(events, js_callbacks)
        with mock.patch.dict(
            sys.modules,
            {
                "PyQt6.QtWebEngineCore": fake_core,
                "PyQt6.QtWebEngineWidgets": fake_widgets,
            },
        ):
            w = _QtWebEngineLitresBrowserWidget()
            self.assertIsNone(w._profile.parent_arg)

            received: list = []
            w.fetch_captured_api(received.append)
            self.assertEqual(len(js_callbacks), 1)

            events.clear()
            w.detach_native_view()
            self.assertEqual(
                events,
                [
                    "cookieAdded.disconnect",
                    "view.stop",
                    "view.setPage:False",
                    "page.deleteLater",
                    "view.deleteLater",
                    "profile.deleteLater",
                ],
            )

            # Late JS callback and cookie event after detach must be ignored safely.
            js_callbacks[0]('[{"method":"GET"}]')
            self.assertEqual(received, [])
            w._on_cookie_added(object())
            self.assertEqual(w._cookies, {})

            w.deleteLater()
            self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
