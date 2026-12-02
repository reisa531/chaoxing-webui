"""Open official links on the local desktop with the connected WebUI session."""

from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from urllib.parse import urlsplit

try:
    from playwright.sync_api import Error as BrowserError
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

    class BrowserError(Exception):
        pass


from webui_catalog import CatalogError


def browser_cookies(jar):
    result = []
    for cookie in jar:
        domain = cookie.domain.lstrip(".").lower()
        if domain != "chaoxing.com" and not domain.endswith(".chaoxing.com"):
            continue
        if cookie.is_expired() or cookie.value is None:
            continue
        attrs = {k.lower(): v for k, v in cookie._rest.items()}
        item = {
            "name": cookie.name,
            "value": cookie.value,
            "domain": cookie.domain,
            "path": cookie.path or "/",
            "secure": cookie.secure,
            "httpOnly": "httponly" in attrs,
        }
        if cookie.expires is not None:
            item["expires"] = cookie.expires
        same_site = (attrs.get("samesite") or "").capitalize()
        if same_site in ("Strict", "Lax", "None"):
            item["sameSite"] = same_site
        result.append(item)
    return result


class OfficialBrowser:
    def __init__(self):
        self.lock = Lock()
        self.worker = None
        self.closed = False
        self.driver = self.context = None

    def open(self, url, cookies):
        if sync_playwright is None:
            raise CatalogError(
                "请安装 requirements-webui.txt 和 Playwright Chromium。", 503
            )
        with self.lock:
            if self.closed:
                raise CatalogError("登录状态已更换，请刷新工作区。", 401)
            # The Playwright driver and all of its pages must use the same thread.
            if self.worker is None:
                self.worker = ThreadPoolExecutor(
                    1, thread_name_prefix="official-browser"
                )
            opened = self.worker.submit(self._navigate, url, cookies)
        opened.result()

    def _stop(self):
        if self.driver is not None:
            try:
                self.driver.stop()
            finally:
                self.driver = self.context = None

    def _new_tab(self):
        if self.context is not None:
            try:
                return self.context.new_page()
            except BrowserError:
                # Closing the desktop window also closes its browser context.
                self._stop()
        self.driver = sync_playwright().start()
        browser = self.driver.chromium.launch(headless=False, timeout=15000)
        self.context = browser.new_context()
        return self.context.new_page()

    def _navigate(self, url, cookies):
        try:
            page = self._new_tab()
        except BrowserError as exc:
            self._stop()
            raise CatalogError(
                "无法打开本机浏览器。请确认桌面可用，且已运行 python -m playwright install chromium。",
                503,
            ) from exc
        try:
            self.context.add_cookies(cookies)
            page.bring_to_front()
            response = page.goto(url, wait_until="commit", timeout=15000)
        except BrowserError as exc:
            raise CatalogError("学习通页面未能打开，请检查网络或重新点击。") from exc
        destination = urlsplit(page.url)
        if (response and response.status == 401) or (
            destination.hostname == "passport2.chaoxing.com"
            and "login" in destination.path.lower()
        ):
            raise CatalogError("学习通要求重新登录，请在 WebUI 断开后重新连接。", 401)
        if response and response.status >= 400:
            raise CatalogError("学习通暂时无法显示该页面，请查看已打开的官网窗口。")

    def close(self):
        with self.lock:
            self.closed = True
            if self.worker is not None:
                stopped = self.worker.submit(self._stop)
                self.worker.shutdown(wait=False)
                self.worker = None
                return stopped
