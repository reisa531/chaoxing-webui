import io
import os
import tempfile
import unittest
import wave
from base64 import b64encode
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from api.run_history import RunHistory, recent_runs
from tests.test_webui import COURSE
from webui_catalog import Catalog, CatalogError, chapter_url
from webui_script import process_quiz
from webui_settings import defaults
from webui_study import Task, run, sync_playwright

QUIZ = """<form method="post" action="/mooc-ans/work/addStudentWorkNew"><input type="hidden" name="workId" value="1">
<div class="singleQuesId" data="7"><div class="TiMu" data="0"><div class="Zy_TItle">作品名称？</div>
<ul><li><label><input type="radio" name="q" value="A">A. 甲</label></li><li><label><input type="radio" name="q" value="B">B. 乙</label></li></ul></div></div>
<button type="button">暂存</button><button type="button" onclick="document.querySelector('output').textContent='提交成功'">提交</button><output></output></form>"""


class StudyModesTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = defaults()
        self.cfg["tiku"].update(
            provider="TikuGo",
            delay="0",
            check_llm_connection="false",
            submit="true",
            cover_rate="1",
        )
        self.catalog = Catalog()
        self.catalog.courses["12-21"] = COURSE
        self.addCleanup(self.catalog.http.close)
        self.points = [
            dict(
                id=str(i),
                title="章节" + str(i),
                locked=False,
                visited=False,
                url=chapter_url(COURSE, str(i)),
            )
            for i in (1, 2)
        ]
        self.enterContext(patch.object(Catalog, "contents", return_value=self.points))
        self.enterContext(
            patch(
                "webui_study.RunHistory",
                side_effect=lambda total, **kw: RunHistory(total, self.folder, **kw),
            )
        )
        self.bank = Mock(true_list=["正确"], false_list=["错误"])
        self.bank.query_all.return_value = ["B"]
        self.enterContext(patch("webui_study.answer_service", return_value=self.bank))
        self.page = Mock(text=QUIZ, url="https://mooc1.chaoxing.com/mooc-ans/api/work")

    def test_script_queue_without_any_browser(self):
        task = Task("script")
        self.enterContext(
            patch(
                "webui_study.sync_playwright",
                side_effect=AssertionError("browser launched"),
            )
        )
        self.enterContext(
            patch.object(
                self.catalog,
                "cards",
                side_effect=[
                    [([{"type": "video"}], {})],
                    [([{"type": "workid", "jobid": "work-1"}], {})],
                ],
            )
        )
        self.enterContext(
            patch.object(self.catalog, "work_page", return_value=self.page)
        )
        post = self.enterContext(
            patch.object(
                self.catalog.http,
                "post",
                return_value=Mock(
                    status_code=200, **{"json.return_value": {"status": True}}
                ),
            )
        )
        run(task, self.catalog, ["12-21"], self.cfg)
        self.assertEqual((task.pending, task.processed), (1, 1))
        self.assertEqual(post.call_args.kwargs["data"]["answer7"], "B")
        self.assertEqual(post.call_args.kwargs["data"]["pyFlag"], "")
        self.assertEqual(
            [e["outcome"] for e in recent_runs(self.folder)[0]["events"]],
            ["pending", "success"],
        )

    def test_run_only_selected_chapter(self):
        self.cfg.update(start_chapter="1", only_chapter=True)
        with patch("webui_study.run_chapter") as run_chapter:
            task = Task("script")
            run(task, self.catalog, ["12-21"], self.cfg)
        self.assertEqual(task.total, 1)
        run_chapter.assert_called_once()
        self.assertEqual(run_chapter.call_args.args[4]["id"], "1")

    def test_visited_script_chapter_still_processes_unconfirmed_quiz(self):
        from webui_study import run_chapter

        self.cfg["tiku"]["wait_for_receipt"] = "true"
        task = Task("script")
        point = {**self.points[0], "visited": True}
        with (
            patch.object(
                self.catalog,
                "cards",
                return_value=[
                    ([{"type": "video"}, {"type": "workid", "jobid": "work-1"}], {})
                ],
            ),
            patch.object(self.catalog, "work_page", return_value=self.page),
            patch.object(
                self.catalog.http,
                "post",
                return_value=Mock(
                    status_code=200, **{"json.return_value": {"status": True}}
                ),
            ) as post,
        ):
            run_chapter(
                task, self.catalog, None, "12-21", point, self.bank, self.cfg, Mock()
            )
        self.assertEqual(task.processed, 1)
        self.assertEqual(post.call_args.kwargs["data"]["answer7"], "B")
        self.assertEqual(post.call_args.kwargs["data"]["pyFlag"], "")

    @unittest.skipUnless(
        os.environ.get("CX_BROWSER_TESTS") and sync_playwright,
        "requires Playwright Firefox",
    )
    def test_visited_chapter_opens_only_unconfirmed_quiz_then_advances(self):
        from webui_study import run_chapter

        self.cfg["tiku"]["wait_for_receipt"] = "true"
        first, second = [
            {
                **p,
                "visited": True,
                "url": "https://mooc1.chaoxing.com/lesson/" + p["id"],
            }
            for p in self.points
        ]
        job = {"type": "workid", "jobid": "work-1"}

        def cards(course, chapter, **kwargs):
            return [([{**job, "passed": chapter == second["id"]}], {})]

        task = Task("quiet")
        clicks = []
        html = (
            """<!doctype html><ul class="prev_ul"><li onclick="console.log('video')">1学习视频</li><li onclick="document.querySelector('section').hidden=false;console.log('quiz')">2学习测验</li></ul><section hidden>"""
            + QUIZ.replace(
                "document.querySelector('output').textContent='提交成功'",
                "if(document.querySelector('input[value=B]').checked){console.log('submitted');document.querySelector('output').textContent='提交成功'}",
            )
            + "</section>"
        )
        with (
            sync_playwright() as pw,
            patch.object(self.catalog, "cards", side_effect=cards),
            patch.object(Catalog, "chapter_confirmed", return_value=True),
        ):
            browser = pw.firefox.launch()
            page = browser.new_page()
            page.on("console", lambda msg: clicks.append(msg.text))
            page.route(
                "**/lesson/*",
                lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=html),
            )
            for point in (first, second):
                run_chapter(
                    task,
                    self.catalog,
                    page,
                    "12-21",
                    point,
                    self.bank,
                    self.cfg,
                    Mock(),
                )
            browser.close()
        self.assertEqual(clicks, ["quiz", "submitted"])
        self.assertEqual(task.processed, 2)
        self.bank.query_all.assert_called_once()

    def test_script_quiz_draft_existing_answers_and_unconfirmed_response(self):
        task = Task("script")
        fields = dict(self.cfg["tiku"], submit="false")
        post = self.enterContext(
            patch.object(
                self.catalog.http,
                "post",
                return_value=Mock(
                    status_code=200, **{"json.return_value": {"status": True}}
                ),
            )
        )
        self.assertEqual(
            process_quiz(task, self.catalog, self.page, self.bank, fields), "saved"
        )
        self.assertEqual(post.call_args.kwargs["data"]["pyFlag"], "1")
        post.return_value.json.return_value = {"status": False}
        with self.assertRaises(CatalogError):
            process_quiz(task, self.catalog, self.page, self.bank, fields)
        self.page.text = QUIZ.replace('value="A"', 'value="A" checked')
        self.assertEqual(
            process_quiz(task, self.catalog, self.page, self.bank, fields), "manual"
        )
        self.assertEqual(post.call_count, 2)

    @unittest.skipUnless(
        os.environ.get("CX_BROWSER_TESTS") and sync_playwright,
        "requires Playwright Firefox",
    )
    def test_default_queue_plays_muted_and_continues_after_verification(self):
        from playwright.sync_api import Browser, BrowserType

        wav = io.BytesIO()
        with wave.open(wav, "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", "PCM"))
            audio.writeframes(b"\0" * 16000)
        track = b64encode(wav.getvalue()).decode()
        directory = "".join(
            f'<div id="cur{n}"><a class="clicktitle" href="https://mooc1.chaoxing.com/lesson/{n}">章节{n}</a></div>'
            for n in (1, 2)
        )
        lesson = """<ul class="prev_ul">
            <li onclick="show('media')">1学习视频</li><li onclick="show('quiz')">2学习测验</li></ul>
            <iframe id="content"></iframe>
            <script>function show(kind) { document.getElementById('content').src='/cards/'+kind; }
            show('media');</script>"""
        media = """<div class="ans-cc"><audio controls hidden src=""></audio></div>
            <script>setTimeout(()=>document.body.insertAdjacentHTML('beforeend','<iframe src="/player"></iframe>'),900)</script>"""
        pages = {
            "/mooc2-ans/mycourse/studentcourse": directory,
            "/lesson/1": "<p>请输入验证码</p>",
            "/lesson/2": lesson,
            "/cards/media": media,
            "/cards/quiz": QUIZ,
            "/player": f'<audio controls src="data:audio/wav;base64,{track}"></audio>',
        }
        launch = BrowserType.launch
        new_context = Browser.new_context
        observations = []

        def start(engine, **kwargs):
            self.assertEqual(engine.name, "firefox")
            self.assertTrue(kwargs["headless"])
            return launch(engine, **kwargs)

        def context(browser, **kwargs):
            ctx = new_context(browser, **kwargs)
            ctx.route(
                "**/*",
                lambda route: route.fulfill(
                    content_type="text/html; charset=utf-8",
                    body=pages.get(urlsplit(route.request.url).path, ""),
                ),
            )
            return ctx

        self.enterContext(patch.object(BrowserType, "launch", start))
        self.enterContext(patch.object(Browser, "new_context", context))
        task = Task(self.cfg["study"]["mode"])

        def observe(sample):
            if sample:
                observations.append((sample["muted"], sample["position"]))
            Task.update_playback(task, sample)

        with patch.object(task, "update_playback", side_effect=observe):
            run(task, self.catalog, ["12-21"], self.cfg)
        self.assertEqual((task.pending, task.processed, task.failed), (1, 1, 0))
        self.assertIn("验证", task.pending_items[0]["reason"])
        self.assertTrue(
            any(muted and pos >= 0.9 for muted, pos in observations),
            (observations, task.events),
        )
        self.assertIn("课程页面显示已提交", task.events)

    @unittest.skipUnless(
        os.environ.get("CX_BROWSER_TESTS") and sync_playwright,
        "requires Playwright Firefox",
    )
    def test_shared_browser_lanes_play_concurrently_and_submit_after_media(self):
        from playwright.sync_api import Browser

        from webui_github_bank import make_index
        from webui_settings import answer_service

        self.cfg["study"]["chapter_workers"] = "2"
        self.cfg["course_quiz"] = {
            "12-21": {**self.cfg["tiku"], "provider": "GitHubWeBan"}
        }
        self.points.append({**self.points[-1], "id": "3", "title": "章节3"})
        for p in self.points:
            p["url"] = "https://mooc1.chaoxing.com/lesson/" + p["id"]
        wav = io.BytesIO()
        with wave.open(wav, "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", "PCM"))
            audio.writeframes(b"\0" * 48000)
        data = b64encode(wav.getvalue()).decode()
        html = (
            f'<audio controls src="data:audio/wav;base64,{data}"></audio>'
            + QUIZ.replace(
                "document.querySelector('output').textContent='提交成功'",
                "if(document.querySelector('audio').ended && document.querySelector('input[value=B]').checked){console.log('accepted'); document.querySelector('output').textContent='提交成功'}",
            )
        )
        events = []
        contexts = []
        new_context = Browser.new_context

        def context(browser, **kwargs):
            ctx = new_context(browser, **kwargs)
            contexts.append(ctx)
            ctx.on(
                "console",
                lambda msg: (
                    events.append(("quiz", msg.page.url))
                    if msg.text == "accepted"
                    else None
                ),
            )

            def route(r):
                events.append(("open", r.request.url))
                r.fulfill(content_type="text/html; charset=utf-8", body=html)

            ctx.route("**/*", route)
            return ctx

        task = Task("quiet")
        simultaneous = []
        observe = Task.update_playback

        def sample(lane, playback):
            observe(lane, playback)
            lanes = task.snapshot()["lanes"]
            if len(lanes) == 2 and all(
                x["playback"]
                and x["playback"]["position"] > 0
                and not x["playback"]["paused"]
                for x in lanes
            ):
                simultaneous.append([x["current"] for x in lanes])

        rows = {
            "作品名称？": {"type": 1, "optionList": [{"content": "乙", "isCorrect": 1}]}
        }
        with (
            patch.object(Browser, "new_context", context),
            patch.object(Task, "update_playback", sample),
            patch("webui_github_bank.load_index", return_value=make_index(rows)),
            patch("webui_study.answer_service", side_effect=answer_service),
        ):
            run(task, self.catalog, ["12-21"], self.cfg)
        self.assertEqual(len(contexts), 1)
        self.assertTrue(simultaneous, events)
        self.assertEqual(task.snapshot()["mediaFinished"], 3)
        self.assertEqual(task.snapshot()["processed"], 3)
        self.assertEqual(len([e for e in events if e[0] == "quiz"]), 3)
        self.assertLess(
            next(i for i, e in enumerate(events) if e[0] == "quiz"),
            next(
                i for i, e in enumerate(events) if e == ("open", self.points[-1]["url"])
            ),
        )
