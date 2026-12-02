"""Exercise the WebUI study lifecycle without student accounts or grading services."""

import io
import os
import tempfile
import threading
import time
import unittest
import wave
from base64 import b64encode
from pathlib import Path
from unittest.mock import Mock, patch

from tests.test_webui import COURSE, HEADERS
from webui_catalog import Catalog
from webui_quiz import choice_indexes, perform_quiz
from webui_server import create_app
from webui_settings import import_cli
from webui_study import (
    Skipped,
    Stopped,
    StudyManager,
    Task,
    play_media,
    retry_locked,
    sync_playwright,
)


class TaskAPITest(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.folder = Path(self.temp)

        def worker(task, catalog, keys, cfg):
            task.total = 1
            task.current = catalog.courses[keys[0]]["title"]
            task.attend("等待本人")

        self.mgr = StudyManager(worker)
        self.app = create_app(study_manager=self.mgr, profile_folder=self.folder)
        self.client = self.app.test_client()
        self.enterContext(
            patch("webui_catalog.Chaoxing.get_course_list", return_value=[COURSE])
        )
        self.enterContext(
            patch("webui_catalog.use_cookies", return_value={"_uid": "local-A"})
        )
        self.post("connect", {"mode": "local"})

    def post(self, path, fields):
        return self.client.post("/api/" + path, json=fields, headers=HEADERS)

    def test_profile_fields_and_secret_replacement(self):
        saved = self.post(
            "study/settings",
            {"tiku": {"key": "only-fixture", "provider": "AI", "model": "sample"}},
        )
        self.assertEqual(saved.status_code, 200)
        self.assertNotIn("only-fixture", saved.text)
        self.assertIn("tiku.key", saved.json["saved"])
        self.assertEqual(
            self.post("study/settings", {"study": {"speed": "50"}}).status_code, 400
        )
        self.assertEqual(
            self.post("study/settings", {"study": {"bogus": "yes"}}).status_code, 400
        )
        self.assertIn(
            "tiku.key",
            self.post("study/settings", {"tiku": {"model": "sample-2"}}).json["saved"],
        )
        self.assertNotIn(
            "tiku.key", self.post("study/settings", {"tiku": {"key": ""}}).json["saved"]
        )
        if os.name == "posix":
            self.assertEqual(
                next(self.folder.glob("*.json")).stat().st_mode & 0o777, 0o600
            )

    def test_model_picker_uses_unsaved_connection_then_persists_selection(self):
        account = "study/settings"
        course = "courses/12-21"
        saved = {
            "endpoint": "https://first.example/v1",
            "key": "account-secret",
            "model": "first",
        }
        self.post(account, {"tiku": saved})
        with patch("webui_providers.requests.Session") as factory:
            get = factory.return_value.__enter__.return_value.get
            get.return_value.status_code = 200
            get.return_value.json.return_value = {
                "data": [{"id": "beta"}, {"id": "alpha"}, {"id": "beta"}]
            }
            route = course + "/providers?models=AI"
            self.assertEqual(self.post(route, {}).json["models"], ["alpha", "beta"])
            self.assertEqual(
                get.call_args.kwargs["headers"]["Authorization"],
                "Bearer account-secret",
            )
            get.reset_mock()
            new = "https://second.example/v1/chat/completions"
            for draft in (
                {"endpoint": new},
                {"http_proxy": "http://proxy.example"},
                {"key": ""},
                {"unrelated": "x"},
            ):
                self.assertEqual(self.post(route, draft).status_code, 400)
            get.assert_not_called()
            draft = {"endpoint": new, "key": "course-secret"}
            response = self.post(route, draft)
            self.assertEqual(response.json, {"models": ["alpha", "beta"]})
            self.assertEqual(get.call_args.args[0], "https://second.example/v1/models")
            self.assertEqual(
                get.call_args.kwargs["headers"]["Authorization"], "Bearer course-secret"
            )

            def read(path):
                return self.client.get("/api/" + path, headers=HEADERS).json

            before = read(course + "/quiz-settings")
            self.assertFalse(before["overridden"])
            self.assertEqual(before["settings"]["tiku"]["model"], "first")
            self.assertEqual(
                self.post(
                    course + "/quiz-settings", {"tiku": {**draft, "model": "beta"}}
                ).status_code,
                200,
            )
            self.assertEqual(
                read(course + "/quiz-settings")["settings"]["tiku"]["model"], "beta"
            )
            self.assertEqual(read(account)["settings"]["tiku"]["model"], "first")
            res = self.post(
                "study/providers?models=SiliconFlow", {"siliconflow_key": "sf-secret"}
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(
                get.call_args.args[0], "https://api.siliconflow.cn/v1/models"
            )
            self.assertEqual(
                get.call_args.kwargs["headers"]["Authorization"], "Bearer sf-secret"
            )
            self.assertEqual(
                self.post("courses/other/providers?models=AI", draft).status_code, 404
            )

    def test_course_credentials_follow_their_connection(self):
        from webui_settings import load, save

        save(
            "test",
            {"tiku": {"endpoint": "https://a.example", "key": "account-a"}},
            self.folder,
        )
        save(
            "test", {"tiku": {"key": "course-a", "model": "picked"}}, self.folder, "one"
        )
        save("test", {"tiku": {"endpoint": "https://a.example"}}, self.folder, "two")
        save(
            "test",
            {"tiku": {"endpoint": "https://b.example", "key": "account-b"}},
            self.folder,
        )
        first = load("test", self.folder, "one")["tiku"]
        second = load("test", self.folder, "two")["tiku"]
        self.assertEqual(
            (first["endpoint"], first["key"]), ("https://a.example", "course-a")
        )
        self.assertEqual((second["endpoint"], second["key"]), ("https://a.example", ""))

    def test_chosen_model_and_endpoint_reach_provider(self):
        from webui_settings import answer_service, defaults

        for provider, endpoint, model, key, dest in (
            ("AI", "endpoint", "model", "key", "https://models.example/v1"),
            (
                "SiliconFlow",
                "siliconflow_endpoint",
                "siliconflow_model",
                "siliconflow_key",
                "https://models.example/v1/chat/completions",
            ),
        ):
            fields = {
                **defaults()["tiku"],
                "provider": provider,
                endpoint: "https://models.example/v1/models",
                model: "chosen/id",
                key: "fixture-key",
            }
            with patch("webui_settings.Tiku.get_tiku_from_config") as make:
                make.return_value.DISABLE = False
                answer_service(fields)
                actual = make.call_args.args[0]
                self.assertEqual(
                    (actual[endpoint], actual[model], actual[key]),
                    (dest, "chosen/id", "fixture-key"),
                )

    def test_import_only_selected_cli_fields(self):
        source = self.folder / "input.ini"
        source.write_text(
            "[common]\nusername=fixture-user\npassword=fixture-pass\nspeed=1.5\nauto_sign=true\nadd_learning_count=true\n[tiku]\nprovider=TikuYanxi\ntokens=fixture-secret\n",
            encoding="utf8",
        )
        imported = import_cli("fixture", self.folder, source)
        self.assertEqual(imported["settings"]["study"]["check_sign"], "true")
        self.assertEqual(imported["settings"]["study"]["speed"], "1.5")
        self.assertNotIn("fixture-pass", (self.folder / "fixture.json").read_text())
        self.assertNotIn("fixture-secret", str(imported))
        self.assertNotIn("add_learning_count", imported["settings"]["study"])

    def test_control_and_session_isolation(self):
        self.post("study/settings", {"study": {"mode": "desktop"}})
        self.assertEqual(self.post("study", {"courses": ["unowned"]}).status_code, 400)
        response = self.post("study", {"courses": ["12-21"]})
        self.assertEqual(response.status_code, 201)
        task_id = response.json["id"]

        def status():
            return self.client.get("/api/study", headers=HEADERS).json

        for i in range(100):
            if status()["state"] == "waiting":
                break
            time.sleep(0.01)
        self.assertEqual(status()["state"], "waiting")
        self.assertEqual(self.post("study", {"courses": ["12-21"]}).status_code, 409)
        self.assertEqual(
            self.app.test_client()
            .post("/api/study/" + task_id + "/resume", json={}, headers=HEADERS)
            .status_code,
            401,
        )
        self.assertEqual(self.post("study/wrong-id/stop", {}).status_code, 404)
        self.assertEqual(self.post("study/" + task_id + "/stop", {}).status_code, 200)
        for i in range(100):
            if status()["state"] == "stopped":
                break
            time.sleep(0.01)
        self.assertEqual(status()["state"], "stopped")

    def test_skip_locked_and_interrupt_slow_provider(self):
        client = Mock(spec=Catalog)
        with self.assertRaises(Skipped):
            retry_locked(
                client,
                "12-21",
                {"locked": True},
                Task(),
                {"notopen_action": "continue"},
            )
        client.contents.assert_not_called()
        task = Task()
        ready = threading.Event()
        finished = threading.Event()

        def external():
            ready.set()
            finished.wait(3)

        def stop():
            ready.wait(3)
            task.control("stop")

        threading.Thread(target=stop, daemon=True).start()
        try:
            with self.assertRaises(Stopped):
                task.lookup(external)
        finally:
            finished.set()

    def test_ambiguous_answers_do_not_count(self):
        bank = Mock(true_list=[], false_list=[])
        self.assertEqual(
            choice_indexes("AC", ["A. 甲", "B. 乙", "C. 丙"], "multiple", bank), [0, 2]
        )
        self.assertEqual(choice_indexes("Z", ["A. 甲"], "single", bank), [])
        self.assertEqual(choice_indexes("错", ["正确", "错误"], "judgement", bank), [1])


@unittest.skipUnless(
    os.environ.get("CX_BROWSER_TESTS") and sync_playwright, "requires local Chromium"
)
class NativeBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(3000)
        self.task = Task()
        self.task.attend = Mock(
            side_effect=AssertionError("unexpected manual interaction")
        )

    def test_native_quiz_save_and_submit(self):
        html = """<div class="singleQuesId"><div class="TiMu" data="0"><div class="Zy_TItle">Choose a note</div><ul><li><label><input type="radio" name="q">A. C</label></li><li><label><input type="radio" name="q">B. F</label></li></ul></div></div>
                <button onclick="document.querySelector('output').textContent='保存成功'">暂存</button>
                <button onclick="if(confirm('确定提交？')) document.querySelector('output').textContent='提交成功'">提交</button><output></output>"""
        bank = Mock(true_list=[], false_list=[])
        bank.query_all.return_value = ["B"]
        for submit, result in (("false", "saved"), ("true", "submitted")):
            with self.subTest(submit=submit):
                self.page.set_content(html)
                self.assertEqual(
                    perform_quiz(
                        self.page.main_frame,
                        self.task,
                        bank,
                        {"delay": "0", "cover_rate": "0.9", "submit": submit},
                    ),
                    result,
                )
                self.assertTrue(self.page.locator("input").nth(1).is_checked())
                self.assertFalse(self.page.locator("input").nth(0).is_checked())

    def test_quiz_error_and_question_text_cannot_acknowledge_submission(self):
        from webui_study import NeedsAttention

        self.page.set_content("""<div class="singleQuesId"><div class="TiMu" data="0">
          <div class="Zy_TItle">提交成功</div><ul><li><label><input type="radio">A. 示例</label></li></ul></div></div>
          <button onclick="window.clicks=(window.clicks||0)+1;document.querySelector('output').textContent='未提交成功'">提交</button><output></output>""")
        bank = Mock(true_list=[], false_list=[])
        bank.query_all.return_value = ["A"]
        with self.assertRaises(NeedsAttention):
            perform_quiz(
                self.page.main_frame,
                Task("quiet"),
                bank,
                {"delay": "0", "cover_rate": "1", "submit": "true"},
            )
        self.assertEqual(self.page.evaluate("window.clicks"), 1)

    def test_read_only_receipt_and_existing_draft_do_not_query_or_submit(self):
        from webui_study import NeedsAttention

        bank = Mock()
        task = Task("quiet")
        fields = {"submit": "true", "cover_rate": "1", "delay": "0"}
        self.page.set_content(
            '<div class="singleQuesId"><legend>复习</legend></div><output>已提交</output>'
        )
        self.assertEqual(
            perform_quiz(self.page.main_frame, task, bank, fields), "confirmed"
        )
        for markup, reason in [
            ('<div class="singleQuesId"><legend>已提交</legend></div>', "没有可用"),
            (
                '<div class="singleQuesId"><input type=radio checked></div><button>提交</button>',
                "已有作答草稿",
            ),
            (
                '<div class="singleQuesId"><span class="font-cxsecret">示例</span></div><button>提交</button>',
                "保护字体",
            ),
        ]:
            self.page.set_content(markup)
            with self.assertRaisesRegex(NeedsAttention, reason):
                perform_quiz(self.page.main_frame, task, bank, fields)
            self.assertEqual(task.needs_answer, reason == "保护字体")
        bank.query_all.assert_not_called()

    def test_external_submission_visible_after_refreshing_only_the_quiz_viewer(self):
        from webui_study import refreshed_work_receipts

        submitted = False
        opened = []

        def route(req):
            from urllib.parse import urlsplit

            path = urlsplit(req.request.url).path
            opened.append((req.request.method, path))
            if path == "/lesson":
                html = '<iframe src="/ananas/modules/work/index.html"></iframe>'
            elif path.endswith("/index.html"):
                html = '<iframe src="/mooc-ans/work/attempt?originJobId=work-123"></iframe>'
            else:
                html = (
                    "<output>已提交</output>" if submitted else "<button>提交</button>"
                )
            req.fulfill(
                content_type="text/html; charset=utf-8", body="<!doctype html>" + html
            )

        self.page.route("**/*", route)
        self.page.goto("https://mooc1.chaoxing.com/lesson")
        self.assertEqual(refreshed_work_receipts(self.page), set())
        submitted = True
        self.assertEqual(refreshed_work_receipts(self.page), {"123"})
        self.assertEqual(opened.count(("GET", "/lesson")), 1)
        self.assertTrue(all(method == "GET" for method, _ in opened))

    def test_real_audio_reaches_end(self):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\0" * 16000)
        self.page.set_content(
            '<audio controls muted src="data:audio/wav;base64,'
            + b64encode(buf.getvalue()).decode()
            + '"></audio>'
        )
        play_media(self.page.locator("audio"), self.task, "1")
        self.assertTrue(
            self.page.locator("audio").evaluate("e=>e.ended && e.currentTime>=.9")
        )
