"""Run account-scoped study sessions and expose cooperative controls."""

import re
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from threading import Condition, Lock, Thread
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import requests

from api.base import Chaoxing
from api.process import pending_sign_activities
from api.run_history import RunHistory
from webui_browser import (
    BrowserError,
    browser_cookies,
    open_course_page,
    sync_playwright,
)
from webui_catalog import HOME, Catalog, CatalogError
from webui_quiz import (
    QUESTIONS,
    SAVE_ACTIONS,
    SUBMIT_ACTIONS,
    action,
    has_feedback,
    perform_quiz,
    receipt_visible,
)
from webui_script import study_in_script
from webui_settings import answer_service, notify

DONE = {"finished", "failed", "stopped"}
PLATFORM_DONE = re.compile(r"本章节任务已完成|本节任务点已全部完成")
TAB_NAMES = re.compile(
    r"^\s*\d*\s*(?:学习|章节)?(?:视频|音频|测验|测试|阅读|文档|课件|直播|PPT)\s*$",
    re.IGNORECASE,
)
MEDIA = 'video:visible,audio[controls]:visible,audio[src]:not([src=""]),audio:has(source[src])'


class Stopped(Exception):
    pass


class Skipped(Exception):
    pass


class NeedsAttention(Exception):
    pass


class Task:
    def __init__(self, mode="desktop"):
        self.mode = mode
        self.pending = 0
        self.pending_items = []
        self.condition = Condition()
        self.id = uuid4().hex
        self.state = "running"
        self.command = None
        self.detail = ""
        self.current = ""
        self.events = []
        self.lanes = []
        self.verbose = False
        self.diagnostics = []
        self.hold = None
        self.strict = False
        self.expect_quiz = False
        self.needs_answer = False
        self.submitted = False
        self.quiz = None
        self.total = self.processed = self.skipped = self.failed = 0
        self.media = None
        self.playback = None
        self.media_finished = 0

    def snapshot(self):
        with self.condition:
            result = {
                "id": self.id,
                "quiz": self.quiz,
                "strict": self.strict,
                "diagnostics": list(self.diagnostics),
                "holds": [self.hold] if self.hold else [],
                "mode": self.mode,
                "pending": self.pending,
                "pendingItems": list(self.pending_items),
                "state": self.state,
                "playback": self.playback,
                "mediaFinished": self.media_finished,
                "detail": self.detail,
                "current": self.current,
                "events": list(self.events),
                "total": self.total,
                "processed": self.processed,
                "skipped": self.skipped,
                "failed": self.failed,
            }

            lanes = [lane.snapshot() for lane in self.lanes]
            result["lanes"] = [
                {
                    k: lane[k]
                    for k in (
                        "id",
                        "current",
                        "detail",
                        "playback",
                        "quiz",
                        "state",
                        "strict",
                    )
                }
                for lane in lanes
                if lane["current"]
            ]
            for lane in lanes:
                for k in ("mediaFinished", "pending", "processed", "skipped", "failed"):
                    result[k] += lane[k]
                result["holds"].extend(lane["holds"])
                result["diagnostics"].extend(lane["diagnostics"])
                result["pendingItems"].extend(lane["pendingItems"])
            result["diagnostics"] = sorted(
                result["diagnostics"], key=lambda row: row["time"]
            )[-200:]
            return result

    def trace(self, message):
        if self.verbose:
            with self.condition:
                self.diagnostics = (
                    self.diagnostics
                    + [
                        {
                            "time": time.time(),
                            "chapter": self.current,
                            "message": message,
                        }
                    ]
                )[-200:]

    def note(self, message):
        with self.condition:
            self.detail = message
            self.trace(message)
            self.events = (self.events + [message])[-60:]

    def update_playback(self, sample):
        with self.condition:
            self.playback = sample

    def control(self, op):
        with self.condition:
            if self.state in DONE or self.state == "stopping":
                raise CatalogError("此任务已结束或正在停止。", 409)
            if op == "stop":
                self.state = "stopping"
            elif op == "pause" and self.state == "running":
                self.state = "paused"
            elif op == "resume" and self.state in ("paused", "waiting"):
                self.state = "running"
            elif op == "skip" and self.current and not self.strict:
                self.command = "skip"
                self.state = "running"
            else:
                raise CatalogError("当前状态下无法执行此操作。", 409)
            for lane in self.lanes:
                # Browser tabs pause together on the owning Playwright thread.
                if op == "stop" or self.mode == "script" and op in ("pause", "resume"):
                    with lane.condition:
                        if lane.state not in DONE and lane.state != "stopping":
                            lane.control(op)
            self.condition.notify_all()

    def skip_lane(self, lane_id, current):
        with self.condition:
            lane = next((entry for entry in self.lanes if entry.id == lane_id), None)
            if not lane or self.state != "running":
                raise CatalogError("正在运行的章节已更换。", 409)
            with lane.condition:
                if not current or lane.current != current:
                    raise CatalogError("正在运行的章节已更换。", 409)
                lane.control("skip")

    def checkpoint(self):
        paused_media = []
        with self.condition:
            if self.state == "paused":
                media = (
                    [self.media]
                    if not self.lanes
                    else [lane.media for lane in self.lanes]
                )
                for player in media:
                    if player is not None and player.evaluate(
                        "e=>{const playing=!e.paused; e.pause(); return playing}"
                    ):
                        paused_media.append(player)
            while self.state == "paused":
                self.condition.wait(0.4)
            if self.state == "stopping":
                raise Stopped()
            if self.command == "skip":
                self.command = None
                raise Skipped()
        for player in paused_media:
            player.evaluate("e=>e.play().catch(()=>{})")

    def attend(self, message):
        self.checkpoint()
        if self.mode != "desktop" or self.strict:
            raise NeedsAttention(message)
        with self.condition:
            if self.state == "stopping":
                raise Stopped()
            if self.command == "skip":
                self.command = None
                raise Skipped()
            self.note(message)
            self.state = "waiting"
            while self.state == "waiting":
                self.condition.wait()
        self.checkpoint()

    def defer(self, title, reason, url, *, course=None, chapter=None):
        with self.condition:
            self.pending += int(chapter is not None)
            self.pending_items.append(
                {
                    "title": title,
                    "reason": reason,
                    "url": url,
                    "course": course,
                    "chapter": chapter,
                }
            )
            self.note(f"待处理：{title} · {reason}")

    def lookup(self, fn):
        result = Future()

        def work():
            try:
                result.set_result(fn())
            except Exception as exc:
                result.set_exception(exc)

        Thread(target=work, daemon=True).start()
        while not result.done():
            self.delay(0.15)
        self.checkpoint()
        return result.result()

    def delay(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.checkpoint()
            time.sleep(min(0.25, max(0, until - time.monotonic())))


def clone_catalog(original):
    client = Catalog()
    client.http.cookies.update(original.http.cookies.copy())
    client.courses = dict(original.courses)
    client.owner = original.owner
    return client


class StudyManager:
    def __init__(self, runner=None):
        self.runner = runner or run
        self.tasks = {}
        self.lock = Lock()

    def current(self, owner):
        with self.lock:
            return self.tasks.get(owner)

    def stop_session(self, owner):
        task = self.current(owner)
        if task:
            with task.condition:
                if task.state not in DONE and task.state != "stopping":
                    task.control("stop")

    def start(self, catalog, keys, config, *, task_id=None):
        if (
            not isinstance(keys, list)
            or not keys
            or not all(isinstance(k, str) and k in catalog.courses for k in keys)
        ):
            raise CatalogError("请选择当前账号的课程。", 400)
        with self.lock:
            existing = self.tasks.get(catalog.owner)
            if existing and existing.snapshot()["state"] not in DONE:
                raise CatalogError("当前账号已有学习任务。", 409)
            task = Task(config["study"].get("mode", "quiet"))
            if task_id is not None:
                task.id = task_id
            client = clone_catalog(catalog)
            self.tasks[catalog.owner] = task

            def worker():
                try:
                    self.runner(task, client, list(dict.fromkeys(keys)), config)
                    task.checkpoint()
                    state = "finished"
                except Stopped:
                    state = "stopped"
                except Exception as exc:
                    task.note(
                        str(exc)
                        if isinstance(exc, CatalogError)
                        else (
                            "课程窗口已关闭或无法启动，请检查浏览器安装并重新开始。"
                            if isinstance(exc, BrowserError)
                            else "任务出错，请检查课程或服务设置后重试。"
                        )
                    )
                    state = "failed"
                finally:
                    client.http.close()
                with task.condition:
                    task.state = state
                    task.current = ""
                    task.hold = task.playback = task.quiz = None
                if (
                    (
                        task.mode == "desktop"
                        or config["study"].get("notify_background") == "true"
                    )
                    and state in ("finished", "failed")
                    and config["notification"]["provider"]
                ):
                    try:
                        notify(
                            config["notification"],
                            "学习任务" + ("已结束" if state == "finished" else "出错"),
                        )
                    except Exception:
                        task.note("外部通知发送失败。")

            task.worker_thread = Thread(target=worker, name="study", daemon=True)
            task.worker_thread.start()
            return task.snapshot()


def platform_frames(page):
    return [
        f
        for f in page.frames
        if (urlsplit(f.url).hostname or "").endswith(".chaoxing.com")
        and urlsplit(f.url).scheme == "https"
        and "/exam" not in urlsplit(f.url).path.lower()
    ]


def needs_attention(frames):
    return any(
        has_feedback(
            f, re.compile(r"^(请输入验证码|请完成人脸识别|请完成身份验证|安全验证)$")
        )
        for f in frames
    )


def playback_interruption(frame, sample):
    position = int(sample["position"])
    timecode = f"{position // 60}:{position % 60:02d}"
    visible = frame.locator("body").inner_text(timeout=2000)
    for pattern, reason in (
        (r"人脸识别|身份验证|验证码|安全验证", "播放器显示了验证提示"),
        (
            r"其他设备正在播放|其他窗口正在播放|已有视频正在播放",
            "播放器提示有其他播放会话",
        ),
        (r"请先作答|请完成答题|提交答案|Submit Answer", "播放器显示了视频内答题提示"),
        (r"网络错误|网络异常|网络连接失败|network error", "播放器显示了网络错误"),
    ):
        if re.search(pattern, visible, re.IGNORECASE):
            return f"{timecode} · {reason}。"
    if sample["error"]:
        return f"{timecode} · 官方播放器报告媒体错误（代码 {sample['error']}）。"
    if sample["buffering"]:
        return f"{timecode} · 官方播放器缓冲超过一分钟。"
    return f"{timecode} · 官方播放器暂停，页面未显示具体原因。"


def play_media(player, task, speed):
    task.media = player
    try:
        task.note("正在打开课程播放器")
        if task.mode == "quiet":
            player.evaluate("e=>{e.muted=true}")
        frame = player.element_handle().owner_frame()
        start_button = frame.locator(
            ".vjs-big-play-button:visible, .vjs-play-control:visible"
        ).first
        if start_button.count() and player.evaluate("e=>e.paused && !e.ended"):
            start_button.click()
        # Select the speed only when the native course player offers it.
        if float(speed) != 1:
            menu = frame.locator(".vjs-playback-rate:visible").first
            label = re.compile(
                "^" + re.escape(format(float(speed), "g")) + r"\s*[xX倍]$"
            )
            option = frame.get_by_role("menuitemradio", name=label).first
            try:
                if menu.count():
                    player.hover(timeout=1200)
                    menu.hover(timeout=1200)
                if option.count() and option.is_visible():
                    option.click(timeout=1200)
            except BrowserError:
                if frame.is_detached():
                    raise
            if player.evaluate("e=>e.playbackRate") != float(speed):
                task.note("播放器未提供所选倍速，沿用当前速度")
        if not player.evaluate("e=>e.ended"):
            player.evaluate("e=>{e.play().catch(()=>{});}")
            task.delay(0.4)
        last_position = None
        last_progress = time.monotonic()
        while True:
            task.checkpoint()
            sample = player.evaluate("""e => ({position:e.currentTime,
                duration:Number.isFinite(e.duration) ? e.duration : null, rate:e.playbackRate,
                buffering:e.readyState<3, muted:e.muted, paused:e.paused, ended:e.ended, error:e.error?.code || 0})""")
            task.update_playback(sample)
            if sample["ended"]:
                break
            if task.mode == "quiet":
                position = sample["position"]
                if position != last_position:
                    last_position, last_progress = position, time.monotonic()
                elif time.monotonic() - last_progress > 60:
                    raise NeedsAttention(
                        playback_interruption(frame, sample)
                        if sample["paused"] or sample["buffering"]
                        else "官方播放器连续一分钟没有进度。"
                    )
            if sample["error"]:
                raise CatalogError(playback_interruption(frame, sample))
            if sample["paused"] and not sample["buffering"]:
                task.attend(playback_interruption(frame, sample))
            task.delay(0.6)
        with task.condition:
            task.media_finished += 1
            task.note("课程播放器已播放至结尾")
    finally:
        task.media = None
        task.update_playback(None)
        try:
            player.evaluate("e=>{if(!e.ended)e.pause()}", timeout=500)
        except BrowserError:
            pass


def retry_locked(client, key, chapter, task, options):
    tries = 0
    while chapter["locked"]:
        if options["notopen_action"] == "continue":
            raise Skipped()
        if options["notopen_action"] == "retry" and tries < 3:
            tries += 1
            task.delay(float(options["retry_interval"]))
        else:
            task.attend("章节尚未开放，需要先完成前置要求。")
        refreshed = client.contents(key)
        chapter = next((p for p in refreshed if p["id"] == chapter["id"]), None)
        if chapter is None:
            raise Skipped()
    return chapter


def wait_for_content(page, task, selector):
    deadline = time.monotonic() + 12
    while True:
        task.checkpoint()
        frames = platform_frames(page)
        try:
            if (
                not frames
                or "passport" in (urlsplit(page.url).hostname or "")
                or needs_attention(frames)
            ):
                task.attend("课程页面要求本人登录或验证。")
                deadline = time.monotonic() + 12
                continue
            if any(f.locator(selector).count() for f in frames if not f.is_detached()):
                return frames
        except BrowserError as exc:
            # Tab changes replace nested course frames while Playwright is inspecting them.
            if not any(
                f.is_detached() for f in frames
            ) and "Execution context was destroyed" not in str(exc):
                raise
        if time.monotonic() >= deadline:
            return platform_frames(page)
        task.delay(0.3)


def study_view(page, task, bank, config, expected=None):
    opts = config["study"]
    task.delay(0.6)
    selector = (
        expected
        or MEDIA
        + ","
        + QUESTIONS
        + ",iframe[src*=document]:visible,iframe[src*=read]:visible"
    )
    frames = wait_for_content(page, task, selector)
    if task.strict and expected is None:
        frames = sorted(
            (f for f in frames if not f.is_detached()),
            key=lambda f: not f.locator(MEDIA).count(),
        )
    handled = False
    for f in frames:
        if f.is_detached():
            continue
        if opts["media"] == "true" and expected != QUESTIONS:
            for player in f.locator(MEDIA).all():
                task.checkpoint()
                play_media(player, task, opts["speed"])
                handled = True
        if (
            opts["quiz"] == "true"
            and expected != MEDIA
            and not f.is_detached()
            and f.locator(QUESTIONS).count()
        ):
            task.expect_quiz = True
            attempts = set()
            if bank:
                bank.set_work_feedback(None)
            result = perform_quiz(f, task, bank, config["tiku"], attempts)
            if result == "saved" and config["tiku"]["submit"] == "true":
                task.attend("已暂存已匹配的答案，覆盖率未达到本课的自动提交门槛。")
            if result == "manual":
                task.note("已返回人工处理的章节测验")
            retries = (
                int(opts["work_max_retries"])
                if opts["work_redo_enabled"] == "true"
                else 0
            )
            for _ in range(retries):
                if (
                    result != "submitted"
                    or f.is_detached()
                    or not has_feedback(f, re.compile("有错题|回答错误"))
                ):
                    break
                redo = action(f, ["重做", "重新作答"])
                if not redo:
                    break
                task.checkpoint()
                feedback = (
                    f.locator(".singleQuesId:visible")
                    .filter(has_text=re.compile("回答错误|答错"))
                    .all_inner_texts()
                )
                bank.set_work_feedback(
                    [text[:800] for text in feedback[:30]]
                    or "上一次提交存在错题，请重新核对答案。"
                )
                redo.click()
                f.locator(QUESTIONS).first.wait_for(state="visible", timeout=5000)
                result = perform_quiz(f, task, bank, config["tiku"], attempts)
            task.submitted = result in ("submitted", "confirmed")
            handled = True
    if (
        not handled
        and expected == QUESTIONS
        and any(
            "/work/" in urlsplit(f.url).path
            and receipt_visible(f)
            and not action(f, SUBMIT_ACTIONS + SAVE_ACTIONS)
            for f in frames
            if not f.is_detached()
        )
    ):
        task.note("官网显示本次测验已提交")
        task.submitted = True
        return
    docs = any(
        f.locator(
            'iframe[src*="/document/"]:visible,iframe[src*="/read/"]:visible'
        ).count()
        for f in frames
        if not f.is_detached()
    )
    if not handled or docs:
        if any(has_feedback(f, PLATFORM_DONE) for f in frames if not f.is_detached()):
            task.note("平台显示本节任务点已完成")
        else:
            task.attend("本章含需要本人阅读或操作的内容。")
            task.note("本人确认已处理当前内容")


def study_chapter(page, chapter, task, bank, config, *, quiz_only=False):
    for attempt in range(3):
        task.checkpoint()
        try:
            response = open_course_page(page, chapter["url"])
        except BrowserError:
            if attempt == 2 or page.is_closed():
                raise
            task.note("课程页加载失败，正在重新打开")
            task.delay(float(config["study"]["retry_interval"]))
            continue
        if response and response.status in (401, 403):
            task.attend("学习通要求本人登录或验证。")
        break
    task.delay(1)
    tabs = page.locator(
        '[role="tab"]:visible, .tabtags span:visible, .tabtags a:visible, .prev_ul li:visible'
    ).filter(has_text=TAB_NAMES)
    names = list(dict.fromkeys(tabs.all_inner_texts()))
    if not names:
        study_view(page, task, bank, config, QUESTIONS if quiz_only else None)
        return
    task.expect_quiz = any(re.search("测验|测试", name) for name in names)
    if quiz_only:
        names = [name for name in names if re.search("测验|测试", name)]
        if not names:
            task.expect_quiz = True
            study_view(page, task, bank, config, QUESTIONS)
            return
    if task.strict:
        names.sort(key=lambda name: bool(re.search("测验|测试", name)))
    studied = False
    for name in names:
        task.checkpoint()
        tab = tabs.filter(has_text=re.compile("^" + re.escape(name) + "$")).first
        if tab.count():
            expected = (
                QUESTIONS
                if re.search("测验|测试", name)
                else MEDIA
                if re.search("视频|音频", name)
                else None
            )
            if (expected == QUESTIONS and config["study"]["quiz"] == "false") or (
                expected == MEDIA and config["study"]["media"] == "false"
            ):
                continue
            selected = tab.evaluate(
                """e => !!e.closest('.active,[aria-selected="true"]')"""
            )
            if not selected:
                tab.click()
            study_view(page, task, bank, config, expected)
            studied = True
    if not studied:
        raise Skipped()


@contextmanager
def study_page(mode, client):
    if mode == "script":
        yield None
        return
    if sync_playwright is None:
        raise CatalogError(
            "请安装 requirements-webui.txt 及所选模式的播放器，或使用纯脚本模式。"
        )
    with sync_playwright() as pw:
        if mode == "quiet":
            try:
                browser = pw.firefox.launch(
                    headless=True, firefox_user_prefs={"media.volume_scale": "0.0"}
                )
            except BrowserError as exc:
                raise CatalogError(
                    "静默播放器启动失败，请运行 python -m playwright install firefox，或选择纯脚本模式。"
                ) from exc
        else:
            browser = pw.chromium.launch(headless=False)
        try:
            context = browser.new_context(locale="zh-CN")
            context.add_cookies(browser_cookies(client.http.cookies))
            page = context.new_page()
            page.set_default_timeout(5000)
            yield page
        finally:
            browser.close()


def run(task, client, keys, config):
    from main import ChapterTask, JobProcessor

    opts = config["study"]
    task.verbose = opts.get("verbose") == "true"
    task.trace(
        f"模式 {task.mode} · 已选 {len(keys)} 门 · 目录并发 {opts['jobs']} · 章节并发 {opts['chapter_workers']}"
    )

    def read_directory(key):
        isolated = clone_catalog(client)
        try:
            points = isolated.contents(key)
            if "start_chapter" in config:
                pos = next(
                    (
                        n
                        for n, p in enumerate(points)
                        if p["id"] == config["start_chapter"] and not p["locked"]
                    ),
                    None,
                )
                if pos is None:
                    raise CatalogError("起始章节不存在或尚未开放。", 400)
                points = [points[pos]] if config.get("only_chapter") else points[pos:]
            return key, points
        finally:
            isolated.http.close()

    task.note("正在读取所选课程的章节目录")
    with ThreadPoolExecutor(max_workers=int(opts["jobs"])) as pool:
        directories = list(pool.map(read_directory, keys))
    task.checkpoint()
    if opts["check_sign"] == "true":
        for key in keys:
            items = pending_sign_activities(
                Chaoxing.get_activity_list(client.course(key), session=client.http)
            )
            if items:
                message = "待本人签到：" + "、".join(str(i["name"]) for i in items)
                if task.mode == "desktop":
                    task.attend(message)
                else:
                    task.defer(client.course(key)["title"], message, HOME, course=key)
    groups = []
    task.total = sum(len(points) for _, points in directories)
    for key, points in directories:
        fields = config.get("course_quiz", {}).get(key, config["tiku"])
        if strict_order(opts, fields):
            if points:
                groups.append((key, points))
            continue
        if task.mode != "desktop" and "start_chapter" not in config:
            points = sorted(
                points, key=lambda p: (p["locked"], not p.get("pendingCount"))
            )
        for chapter in points:
            groups.append((key, [chapter]))
    history = RunHistory(task.total, source=config.get("history_source", "webui"), run_id=task.id)

    def consume(lane, catalog, page, process_queue):
        lane.verbose = task.verbose
        banks = {}

        def process_group(item):
            lane.checkpoint()
            key, chapters = groups[item.index]
            fields = config.get("course_quiz", {}).get(key, config["tiku"])
            if key not in banks:
                lane.trace("题库顺序：" + fields["provider"])
                bank = answer_service(fields) if opts["quiz"] == "true" else None
                if bank and fields["check_llm_connection"] == "true":
                    for provider in getattr(bank, "providers", [bank]):
                        if hasattr(
                            provider, "check_llm_connection"
                        ) and not lane.lookup(provider.check_llm_connection):
                            raise CatalogError("模型连接失败，请检查服务地址和密钥。")
                banks[key] = bank
            for chapter in chapters:
                run_chapter(
                    lane,
                    catalog,
                    page,
                    key,
                    chapter,
                    banks[key],
                    {**config, "tiku": fields},
                    history,
                )
                if lane is not task:
                    task.note(f"{chapter['title']} · {lane.detail}")

        process_queue(process_group)

    def run_workers(width, process_queue):
        with study_page(task.mode, client) as page:
            if width == 1:
                consume(task, client, page, process_queue)
            else:
                task.note(f"章节队列已启动，同时处理最多 {width} 章")
                concurrent_chapters(
                    task, client, page, width,
                    lambda lane, cat, tab: consume(lane, cat, tab, process_queue),
                )

    try:
        if groups:
            entries = [
                ChapterTask(i, points[0], client.course(key))
                for i, (key, points) in enumerate(groups)
            ]
            processor = JobProcessor(
                client, entries, {
                    "jobs": int(opts["chapter_workers"]) if task.mode != "desktop" else 1,
                    "speed": float(opts["speed"]),
                    "notopen_action": opts["notopen_action"],
                    "retry_interval": float(opts["retry_interval"]),
                },
            )
            processor.run(run_workers=run_workers)
    except BaseException:
        history.finish("interrupted")
        raise
    history.finish("finished")
    result = task.snapshot()
    task.note(
        f"章节队列结束：已处理 {result['processed']}，待处理 {result['pending']}，跳过 {result['skipped']}，失败 {result['failed']}"
    )


def strict_order(study, fields):
    return (
        study["quiz"] == "true"
        and fields["submit"] == "true"
        and fields.get("wait_for_receipt") == "true"
    )


def refreshed_work_receipts(page):
    """Reload only the background quiz viewer, then read its official status."""
    receipts = set()
    for wrapper in platform_frames(page):
        if (
            urlsplit(wrapper.url).path != "/ananas/modules/work/index.html"
            or wrapper.is_detached()
        ):
            continue
        try:
            with wrapper.expect_navigation(wait_until="load", timeout=6000):
                wrapper.evaluate("location.reload()")
            wrapper.locator("iframe").first.wait_for(state="attached", timeout=4000)
            for frame in wrapper.child_frames:
                frame.wait_for_url(
                    re.compile(r"/work/"), wait_until="domcontentloaded", timeout=4000
                )
                url = urlsplit(frame.url)
                if (
                    url.scheme != "https"
                    or not (url.hostname or "").endswith(".chaoxing.com")
                    or "/work/" not in url.path
                ):
                    continue
                if not receipt_visible(frame) or action(
                    frame, SUBMIT_ACTIONS + SAVE_ACTIONS
                ):
                    continue
                query = parse_qs(url.query)
                ids = {
                    value.removeprefix("work-")
                    for name in ("originJobId", "oldWorkId")
                    for value in query.get(name, [])
                    if re.fullmatch(r"(?:work-)?[0-9]+", value)
                }
                if len(ids) == 1:
                    receipts.update(ids)
        except BrowserError:
            continue
    return receipts


def await_confirmation(task, client, key, chapter, reason, *, receipt_page=None):
    task.hold = {
        "course": key,
        "chapter": chapter["id"],
        "title": task.current,
        "reason": reason,
        "quiz": task.expect_quiz,
        "needsAnswer": task.needs_answer,
    }
    task.note(reason)

    receipts = set()

    def checked():
        isolated = clone_catalog(client)
        try:
            return isolated.chapter_confirmed(
                key,
                chapter["id"],
                expect_quiz=task.expect_quiz,
                **({"submitted_work": receipts} if receipts else {}),
            )
        finally:
            isolated.http.close()

    try:
        while True:
            task.checkpoint()
            try:
                if task.lookup(checked):
                    task.note("学习通已确认本章任务点完成")
                    return
            except (CatalogError, requests.RequestException):
                task.note("读取学习通完成状态失败，稍后继续核对本章")
            task.delay(30)
            if receipt_page is not None:
                receipts.update(refreshed_work_receipts(receipt_page))
    finally:
        task.hold = None


def run_chapter(task, client, page, key, chapter, bank, config, history):
    opts = config["study"]
    title = client.course(key)["title"]
    task.strict = strict_order(opts, config["tiku"])
    task.expect_quiz = False
    task.needs_answer = False
    task.submitted = False
    before_media = task.media_finished
    task.current = title + " · " + chapter["title"]
    task.quiz = None
    task.note("正在打开章节")
    history.studying(title, chapter["title"], lane=task.id)
    reason = None
    receipt_page = None
    try:
        task.checkpoint()
        opened = retry_locked(client, key, chapter, task, opts)
        if (
            task.mode == "quiet"
            and opened["visited"]
            and opts["work_redo_enabled"] == "false"
        ):
            if opts["quiz"] == "true" and any(
                job["type"] == "workid" and job.get("passed") is not True
                for jobs, _ in client.cards(
                    client.course(key), opened["id"], include_passed_work=True
                )
                for job in jobs
            ):
                task.expect_quiz = True
                receipt_page = page
                task.note("目录已标记完成，正在打开尚无提交回执的测验")
                study_chapter(page, opened, task, bank, config, quiz_only=True)
            else:
                task.note("学习通目录已标记本章完成")
        elif page is None:
            if study_in_script(client, key, opened, task, bank, config) is False:
                raise Skipped()
        else:
            if (
                task.strict
                and opts["media"] == "true"
                and opened.get("pendingCount")
                and opts["work_redo_enabled"] == "false"
                and client.media_completed(key, opened["id"])
            ):
                task.note("学习通已确认本章音视频完成，继续处理测验")
                config = {**config, "study": {**opts, "media": "false"}}
            study_chapter(page, opened, task, bank, config)
        outcome = "success"
    except NeedsAttention as exc:
        outcome = "pending"
        reason = (
            "本章已有音视频播完。" if task.media_finished > before_media else ""
        ) + str(exc)
    except CatalogError as exc:
        outcome = (
            "pending"
            if task.mode != "desktop" and exc.status in (401, 403)
            else "failed"
        )
        reason = str(exc)
    except Skipped:
        outcome, reason = (
            "skipped",
            "已跳过当前章节" if not task.strict else "当前章节尚未开放或没有可处理内容",
        )
    except BrowserError:
        if page is not None and page.is_closed():
            raise
        task.checkpoint()
        outcome, reason = "failed", "章节页面已改变或操作超时。"

    if task.strict and not (outcome == "success" and task.submitted):
        await_confirmation(
            task,
            client,
            key,
            chapter,
            reason or "等待学习通确认本章任务点和测验状态",
            receipt_page=receipt_page,
        )
        outcome, reason = "success", None
    if outcome == "success":
        task.processed += 1
    elif outcome == "pending":
        task.defer(
            task.current, reason, chapter["url"], course=key, chapter=chapter["id"]
        )
    else:
        if outcome == "failed":
            task.failed += 1
        else:
            task.skipped += 1
        task.note(reason)
    history.record(title, chapter["title"], outcome, reason=reason, lane=task.id)
    with task.condition:
        task.current = ""
        task.quiz = None
        task.command = None
        task.strict = False


def concurrent_chapters(task, client, page, width, consume):
    """Browser lanes share an authenticated context and the Playwright owner thread."""
    with task.condition:
        task.checkpoint()
        task.lanes = [Task(task.mode) for _ in range(width)]

    def worker(lane, tab):
        catalog = clone_catalog(client)
        try:
            consume(lane, catalog, tab)
        finally:
            catalog.http.close()
            with lane.condition:
                lane.current = ""
                lane.state = "finished"
                lane.quiz = None

    if page is None:
        from concurrent.futures import as_completed

        with ThreadPoolExecutor(max_workers=width) as pool:
            futures = [pool.submit(worker, lane, None) for lane in task.lanes]
            try:
                for future in as_completed(futures):
                    future.result()
            except BaseException:
                if task.state != "stopping":
                    task.control("stop")
                raise
        return

    from greenlet import getcurrent, greenlet

    scheduler = getcurrent()

    def yield_delay(lane, seconds):
        deadline = time.monotonic() + seconds
        while True:
            lane.checkpoint()
            if time.monotonic() >= deadline:
                return
            scheduler.switch()

    tabs = [page] + [page.context.new_page() for _ in range(width - 1)]
    fibers = []
    for lane, tab in zip(task.lanes, tabs):
        lane.delay = lambda seconds, lane=lane: yield_delay(lane, seconds)
        fibers.append(greenlet(lambda lane=lane, tab=tab: worker(lane, tab)))
    try:
        while any(not fiber.dead for fiber in fibers):
            task.checkpoint()
            for fiber in fibers:
                if not fiber.dead:
                    fiber.switch()
            time.sleep(0.05)
    finally:
        for fiber in fibers:
            if not fiber.dead:
                try:
                    fiber.throw(Stopped)
                except Stopped:
                    pass
        for tab in tabs[1:]:
            tab.close()
