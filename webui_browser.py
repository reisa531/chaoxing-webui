"""Open official links on the local desktop with the connected WebUI session."""

import re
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

OFFICIAL_VIEWS = {
    "quiz": ("测验|测试|Quiz", "测验"),
    "document": ("文档|课件|PPT", "课件"),
    "read": ("阅读", "阅读"),
    "live": ("直播", "直播"),
    "activities": (r"^\s*(?:(?:课程|课堂)?活动|任务|Activities)\s*$", "活动"),
}


def open_course_page(page, url):
    """Let the official catalogue open its own chapter in the signed-in session."""
    target = urlsplit(url)
    chapter = re.fullmatch(r"cur[0-9]+", target.fragment)
    if not (
        chapter
        and target.hostname == "mooc2-ans.chaoxing.com"
        and target.path == "/mooc2-ans/mycourse/studentcourse"
    ):
        return page.goto(url, wait_until="domcontentloaded", timeout=20000)
    response = page.goto(url, wait_until="domcontentloaded", timeout=20000)
    if (response and response.status >= 400) or urlsplit(page.url).path != target.path:
        return response
    entry = page.locator(f"#{chapter[0]} a.clicktitle").first
    if not entry.count():
        raise CatalogError("学习通目录中找不到这个章节，请刷新课程目录。")
    entry.click(timeout=8000)
    return response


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

    def open(self, url, cookies, *, view=None):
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
            opened = self.worker.submit(self._navigate, url, cookies, view)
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

    def _navigate(self, url, cookies, view=None):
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
            response = open_course_page(page, url)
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

        if view:
            if (
                view == "activities"
                and page.locator(
                    'iframe[src*="/page/active/stuActiveList"]:visible'
                ).count()
            ):
                return
            pattern, label = OFFICIAL_VIEWS[view]
            selector = (
                ".prev_ul li:visible,.tabtags a:visible,.tabtags span:visible,[role=tab]:visible"
                if view != "activities"
                else "a:visible,[role=tab]:visible"
            )
            try:
                page.locator(selector).filter(
                    has_text=re.compile(pattern, re.IGNORECASE)
                ).first.click(timeout=4500)
            except BrowserError:
                if view != "quiz" or not any(
                    f.locator(".singleQuesId:visible").count()
                    for f in page.frames
                    if not f.is_detached()
                ):
                    raise CatalogError(
                        f"官网已打开，未找到单独的{label}标签，请在页面中选择。", 409
                    )

    def close(self):
        with self.lock:
            self.closed = True
            if self.worker is not None:
                stopped = self.worker.submit(self._stop)
                self.worker.shutdown(wait=False)
                self.worker = None
                return stopped
