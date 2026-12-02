import base64
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

from tests.test_webui import COURSE, HEADERS, POINT, QUESTIONS
from webui_catalog import Catalog
from webui_server import create_app
from webui_settings import defaults
from webui_study import StudyManager, Task


class CliControlsTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.catalog = Catalog()
        self.enterContext(
            patch("webui_catalog.use_cookies", return_value={"_uid": "fixture"})
        )
        self.enterContext(
            patch(
                "webui_catalog.Chaoxing.get_course_list",
                return_value=[
                    COURSE,
                    {**COURSE, "clazzId": "22"},
                    {**COURSE, "courseId": "13"},
                ],
            )
        )
        self.enterContext(
            patch(
                "webui_catalog.Chaoxing.get_course_point",
                return_value={"points": [POINT]},
            )
        )
        self.browser = self.enterContext(
            patch("webui_server.OfficialBrowser")
        ).return_value
        self.client = create_app(
            lambda: self.catalog, list, profile_folder=self.folder
        ).test_client()
        self.owner = self.post("connect", {"mode": "local"}).json["owner"]

    def post(self, path, fields):
        return self.client.post("/api/" + path, json=fields, headers=HEADERS)

    def test_cli_ids_and_atomic_import(self):
        select = lambda ids: self.post("courses/select", {"ids": ids})
        self.assertEqual(select("12， 12").json["courses"], ["12-21", "12-22"])
        for all_ids in ("*", "all"):
            self.assertEqual(len(select(all_ids).json["courses"]), 3)
        for invalid in ("  ", "12,999", "*,12", None):
            self.assertEqual(select(invalid).status_code, 400)
        path = "study/settings/import"
        content = "\ufeff[common]\ncourse_list=12\njobs=3\nspeed=1.5\nauto_sign=YES\nadd_learning_count=on\npassword=login-secret"
        out = self.post(path, {"content": content}).json
        self.assertEqual(out["selectedCourses"], ["12-21", "12-22"])
        self.assertEqual(out["settings"]["study"]["chapter_workers"], "3")
        self.assertEqual(out["settings"]["study"]["jobs"], "1")
        self.assertEqual(out["settings"]["study"]["check_sign"], "true")
        self.assertEqual(len(out["importNotes"]), 2)
        saved = next(self.folder.glob("*.json"))
        before = saved.read_bytes()
        self.assertNotIn(b"login-secret", before)
        for content in (
            "[broken",
            "[common]\njobs=2\ncourse_list=999",
            "[common]\npassword=only",
        ):
            self.assertEqual(self.post(path, {"content": content}).status_code, 400)
            self.assertEqual(saved.read_bytes(), before)
        self.assertIsNone(self.client.get("/api/study", headers=HEADERS).json)

    def test_original_fonts_and_provider_suggestions(self):
        root = "courses/12-21/chapters"
        self.client.get("/api/" + root, headers=HEADERS)
        route = root + "/9/"
        encoded = base64.b64encode(b"OTTOmock-binary-data").decode()
        style = (
            '<style id="cxSecretStyle">@font-face{src:url(data:application/font-ttf;charset=utf-8;base64,'
            + encoded
            + ")}</style>"
        )
        marked = QUESTIONS.replace('class="Zy_TItle"', 'class="Zy_TItle font-cxsecret"')
        jobs = [{"type": "workid", "jobid": str(n)} for n in range(4)]
        self.enterContext(
            patch.object(self.catalog, "cards", return_value=[(jobs, {})])
        )
        pages = [style + marked, style + marked, marked, QUESTIONS]
        self.enterContext(
            patch.object(
                self.catalog,
                "work_page",
                side_effect=lambda c, ch, j, i: Mock(text=pages[int(j["jobid"])]),
            )
        )
        review = self.client.get("/api/" + route + "review", headers=HEADERS).json
        self.assertEqual(review["unavailable"], 1)
        (font_id,) = review["fonts"]
        self.assertEqual(review["fonts"][font_id], encoded)
        self.assertEqual(
            [q.get("font") for q in review["questions"]], [font_id, font_id, None]
        )
        bank = self.enterContext(patch("webui_settings.answer_service"))
        bank.return_value.query_all.return_value = ["B"]
        self.assertEqual(self.post(route + "suggestions", {}).json["total"], 1)
        self.assertEqual(
            [q["id"] for q in bank.return_value.query_all.call_args.args[0]], ["3-7"]
        )
        pages[3] = style + marked
        bank.reset_mock()
        self.assertEqual(
            self.post(route + "suggestions", {}).json, {"answers": {}, "total": 0}
        )
        bank.assert_not_called()

    def test_single_chapter_action_never_falls_back_to_a_whole_course(self):
        fields = {"courses": ["12-21"], "startChapter": "9"}
        with patch("webui_server.CliStudyManager.start", return_value={"state": "running"}) as start:
            self.assertEqual(self.post("study/chapter", {"courses": ["12-21"]}).status_code, 400)
            start.assert_not_called()
            self.assertEqual(self.post("study/chapter", fields).status_code, 201)
            self.assertTrue(start.call_args.args[2]["only_chapter"])
            self.assertEqual(self.post("study", fields).status_code, 201)
            self.assertFalse(start.call_args.args[2]["only_chapter"])

    def test_readable_practice_uses_cli_glyphs_and_preserves_draft_values(self):
        from api.cxsecret_font import fonthash_dao

        font = FontBuilder(1000, isTTF=True)
        names = [".notdef", "known", "unknown"]
        font.setupGlyphOrder(names)
        font.setupCharacterMap({0xE000: "known", 0xE001: "unknown"})
        glyphs = {}
        for index, name in enumerate(names):
            pen = TTGlyphPen(None)
            if index:
                pen.moveTo((0, 0))
                pen.lineTo((40 * index, 0))
                pen.lineTo((0, 40))
                pen.closePath()
            glyphs[name] = pen.glyph()
        font.setupGlyf(glyphs)
        font.setupHorizontalMetrics({name: (500, 0) for name in names})
        font.setupHorizontalHeader(ascent=700, descent=-200)
        font.setupNameTable({"familyName": "Practice", "styleName": "Regular"})
        font.setupOS2()
        font.setupPost()
        output = BytesIO()
        font.save(output)
        encoded = base64.b64encode(output.getvalue()).decode()
        self.enterContext(
            patch.dict(fonthash_dao.hash_map, {"8dc610848cded5745617aaafc721381c": "uni5B89"})
        )
        style = f'<style id="cxSecretStyle">@font-face{{src:url(data:font/ttf;base64,{encoded})}}</style>'
        known = QUESTIONS.replace("作品名称？", '读 <span class="font-cxsecret">&#xE000;</span>')
        known = known.replace("甲", '<b class="font-cxsecret">&#xE000;</b>')
        page = Mock(text=style + known)
        job = {"type": "workid", "jobid": "example"}
        self.enterContext(patch.object(self.catalog, "cards", return_value=[([job], {})]))
        self.enterContext(patch.object(self.catalog, "work_page", return_value=page))
        route = "/api/courses/12-21/chapters"
        self.client.get(route, headers=HEADERS)

        def review():
            return self.client.get(route + "/9/review", headers=HEADERS).json

        result = review()
        (question,) = result["questions"]
        self.assertEqual(
            question["readable"], {"title": "读 安", "options": ["A. 安", "B. 乙"]}
        )
        self.assertEqual(question["options"], ["A. \ue000", "B. 乙"])
        self.assertNotIn("fonts", result)

        page.text += known.replace('data="7"', 'data="8"').replace("&#xE000;", "&#xE001;")
        result = review()
        decoded, fallback = result["questions"]
        self.assertEqual(decoded, question)
        self.assertNotIn("readable", fallback)
        self.assertEqual(result["fonts"][fallback["font"]], encoded)

        page.text += known.replace('data="7"', 'data="10"').replace("&#xE000;", "&#xE123;")
        self.assertNotIn("readable", review()["questions"][-1])

        from webui_github_bank import normalized

        self.post("courses/12-21/quiz-settings", {"tiku": {"provider": "GitHubWeBan"}})
        with patch("webui_github_bank.load_index", return_value={
            (normalized("读 安"), "single"): {normalized("安")},
        }) as index:
            endpoint = "courses/12-21/chapters/9/suggestions"
            self.assertEqual(self.post(endpoint, {}).json, {"answers": {}, "total": 0})
            index.assert_not_called()
            job["passed"] = True
            response = self.post(endpoint, {}).json
            self.assertEqual(response, {
                "total": 1, "answers": {
                    question["id"]: {**question["readable"], "indexes": [0]},
                },
            })

    def test_official_views_and_activity_list(self):
        owner = {"owner": self.owner}
        root = "courses/12-21"
        url = root + "/chapters/9/official"
        self.assertEqual(self.post(url, {**owner, "view": "quiz"}).status_code, 403)
        self.client.get("/api/" + root + "/chapters", headers=HEADERS)
        for view in ("quiz", "read", "document", "live"):
            self.assertEqual(self.post(url, {**owner, "view": view}).status_code, 200)
            self.assertTrue(self.browser.open.call_args.args[0].endswith("#cur9"))
            self.assertEqual(self.browser.open.call_args.kwargs, {"view": view})
        self.assertEqual(
            self.post(root + "/official", {**owner, "view": "activities"}).status_code,
            200,
        )
        self.assertIn("/visit/stucoursemiddle?", self.browser.open.call_args.args[0])
        self.assertNotIn("#cur", self.browser.open.call_args.args[0])
        for route, view in (
            (url, "activities"),
            (root + "/official", "quiz"),
            (url, "https://example.org"),
        ):
            self.assertEqual(self.post(route, {**owner, "view": view}).status_code, 400)
        with patch(
            "webui_catalog.Chaoxing.get_activity_list",
            return_value=[
                {"activeType": 2, "status": 1, "activeId": "11", "name": "签到一"},
                {"activeType": 2, "status": 2, "activeId": "12", "name": "已结束"},
            ],
        ) as read:
            self.assertEqual(
                self.client.get("/api/" + root + "/checkins", headers=HEADERS).json,
                ["签到一"],
            )
            self.assertEqual(
                self.client.get(
                    "/api/courses/other/checkins", headers=HEADERS
                ).status_code,
                404,
            )
            read.assert_called_once_with(COURSE, session=self.catalog.http)

    def test_bounded_chapter_diagnostics(self):
        task, lane = Task("quiet"), Task("quiet")
        task.lanes.append(lane)
        task.note("quiet default")
        self.assertEqual(task.snapshot()["diagnostics"], [])
        lane.current = "Chapter A"
        lane.verbose = task.verbose = True
        task.trace("starting")
        for n in range(203):
            lane.note(str(n))
        logs = task.snapshot()["diagnostics"]
        self.assertEqual(
            (len(logs), logs[0]["message"], logs[-1]["message"], logs[-1]["chapter"]),
            (200, "3", "202", "Chapter A"),
        )

    def test_background_notification_uses_configured_provider(self):
        cfg = defaults()
        cfg["study"]["notify_background"] = "true"
        cfg["notification"]["provider"] = "Bark"
        called = Event()
        manager = StudyManager(lambda *args: None)
        with patch(
            "webui_study.notify", side_effect=lambda *args: called.set()
        ) as notify:
            manager.start(self.catalog, ["12-21"], cfg)
            self.assertTrue(called.wait(2))
            notify.assert_called_once_with(cfg["notification"], "学习任务已结束")
