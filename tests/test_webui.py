import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from api.run_history import RunHistory, recent_runs
from webui_browser import browser_cookies
from webui_catalog import HOME, Catalog, review_questions
from webui_server import create_app

COURSE = {
    "courseId": "12",
    "clazzId": "21",
    "cpi": "45",
    "teacher": "陈老师",
    "title": "音乐史",
    "desc": "",
}
POINT = {"id": "9", "title": "序章", "has_finished": False, "need_unlock": False}
QUESTIONS = '<form><div class="singleQuesId" data="7"><div class="TiMu" data="0"><div class="Zy_TItle">作品名称？</div><ul><li>A. 甲</li><li>B. 乙</li></ul></div></div></form>'
CARD = 'mArg={"defaults":{"knowledgeid":"9","cpi":"45","ktoken":"hidden"},"attachments":[{"type":"workid","isPassed":true,"jobid":"work-73","enc":"secret"}]};'
HEADERS = {"X-WebUI-Request": "1"}


class WebUITest(unittest.TestCase):
    def setUp(self):
        self.course_list = self.enterContext(
            patch("webui_catalog.Chaoxing.get_course_list", return_value=[COURSE])
        )
        self.enterContext(
            patch(
                "webui_catalog.Chaoxing.get_course_point",
                return_value={"points": [POINT]},
            )
        )
        self.enterContext(
            patch("webui_catalog.use_cookies", return_value={"_uid": "test-account"})
        )
        self.catalog = Catalog()
        self.app = create_app(lambda: self.catalog, list)
        self.client = self.app.test_client()

    def connect(self):
        return self.client.post("/api/connect", json={"mode": "local"}, headers=HEADERS)

    def get(self, path):
        return self.client.get(path, headers=HEADERS)

    def test_account_scope_and_disconnect(self):
        self.assertEqual(self.get("/api/courses/12-21/chapters").status_code, 401)
        self.assertEqual(self.connect().json["courses"][0]["teacher"], "陈老师")
        self.assertNotIn("test-account", self.get("/api/session").text)
        self.assertEqual(
            self.app.test_client()
            .get("/api/session", headers=HEADERS)
            .json["connected"],
            False,
        )
        self.assertEqual(self.get("/api/courses/other/chapters").status_code, 404)
        self.client.post("/api/logout", json={}, headers=HEADERS)
        self.assertFalse(self.get("/api/session").json["connected"])

    def test_review_uses_readable_course_and_never_submits(self):
        self.connect()
        route = "/api/courses/12-21/chapters"
        self.assertEqual(self.get(route + "/9/review").status_code, 403)
        self.assertTrue(self.get(route).json[0]["url"].endswith("#cur9"))

        def read(url, params):
            return Mock(
                text=QUESTIONS
                if url.endswith("/api/work")
                else (CARD if params["num"] == 0 else "")
            )

        with (
            patch.object(self.catalog.http, "get", side_effect=read),
            patch.object(self.catalog.http, "post") as post,
        ):
            result = self.get(route + "/9/review")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["questions"][0]["options"], ["A. 甲", "B. 乙"])
        self.assertNotIn("secret", result.text)
        post.assert_not_called()
        self.assertEqual(review_questions("<html>教师未发布</html>"), [])

    def test_local_requests_and_missing_login(self):
        self.assertEqual(self.client.get("/api/runs").status_code, 403)
        self.assertEqual(
            self.client.get(
                "/api/runs", headers={**HEADERS, "Origin": "https://other.example"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                "/api/runs", base_url="http://unexpected.example", headers=HEADERS
            ).status_code,
            400,
        )
        with patch("webui_catalog.use_cookies", return_value={}):
            self.assertEqual(self.connect().status_code, 401)
        self.assertEqual(self.get("/api/runs").json, [])

    def test_chapter_progress_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            history = RunHistory(3, folder)
            history.studying("音乐史", "序章")
            self.assertEqual(
                recent_runs(folder)[0]["active"],
                [{"course": "音乐史", "chapter": "序章"}],
            )
            for outcome in ("success", "skipped", "failed"):
                history.record("音乐史", "序章", outcome)
            history.finish("finished")
            (run,) = recent_runs(folder)
            self.assertEqual((run["success"], run["failed"], run["skipped"]), (1, 1, 1))
            self.assertEqual(run["status"], "finished")
            self.assertEqual(len(run["events"]), 3)
            self.assertNotIn("pid", run)
            self.assertFalse(run["active"])

    def test_review_with_published_markup(self):
        markup = '<div class="singleQuesId" data="8"><div><span class="newZy_TItle">填空题</span> 乐谱的作者？</div><ul><li>甲</li></ul></div>'
        (question,) = review_questions(markup)
        self.assertIn("乐谱的作者", question["title"])
        self.assertEqual(question["options"].splitlines(), ["甲"])

    def test_official_links_use_current_login_and_catalog(self):
        portal = "/api/official"
        chapter = "/api/courses/12-21/chapters/9/official"
        manager = self.enterContext(patch("webui_server.OfficialBrowser"))
        opened = manager.return_value.open

        def post(path, data):
            return self.client.post(path, json=data, headers=HEADERS)

        self.assertEqual(post(portal, {}).status_code, 401)
        owner = {"owner": self.connect().json["owner"]}
        self.assertEqual(post(chapter, owner).status_code, 403)
        self.assertEqual(post(portal, {"owner": "stale"}).status_code, 409)
        self.assertEqual(self.client.post(portal, json=owner).status_code, 403)
        opened.assert_not_called()
        self.assertEqual(
            post(portal, {**owner, "url": "https://example.org"}).json, {"opened": True}
        )
        self.assertEqual(opened.call_args.args[0], HOME)
        self.assertEqual(opened.call_args.args[1][0]["value"], "test-account")
        target = self.get("/api/courses/12-21/chapters").json[0]["url"]
        self.assertEqual(post(chapter, owner).json, {"opened": True})
        self.assertEqual(opened.call_args.args[0], target)
        self.catalog.chapters["12-21"]["9"] = {**POINT, "need_unlock": True}
        self.assertEqual(post(chapter, owner).status_code, 403)
        self.assertEqual(opened.call_count, 2)
        post("/api/logout", {})
        manager.return_value.close.assert_called_once()
        self.assertEqual(post(portal, owner).status_code, 401)

    def test_official_window_lifetime_follows_the_webui_login(self):
        first, second, third = Mock(), Mock(), Mock()
        self.enterContext(
            patch("webui_server.OfficialBrowser", side_effect=[first, second, third])
        )
        owner = self.connect().json["owner"]
        other = self.app.test_client()
        other.post("/api/connect", json={"mode": "local"}, headers=HEADERS)
        self.connect()
        first.close.assert_called_once()
        second.close.assert_not_called()
        with patch("webui_server.monotonic", return_value=float("inf")):
            self.assertEqual(
                self.client.post(
                    "/api/official", json={"owner": owner}, headers=HEADERS
                ).status_code,
                401,
            )
        third.close.assert_called_once()
        self.assertTrue(other.get("/api/session", headers=HEADERS).json["connected"])

    def test_browser_cookie_domains_expiry_and_flags(self):
        jar = self.catalog.http.cookies
        end = int(time.time()) + 600
        jar.set(
            "ticket",
            "fixture",
            domain=".chaoxing.com",
            path="/course",
            secure=True,
            expires=end,
            rest={"httponly": None, "SameSite": "strict"},
        )
        jar.set("host", "only", domain="i.chaoxing.com", rest={})
        jar.set("old", "expired", domain=".chaoxing.com", expires=end - 1200)
        jar.set("foreign", "omit", domain="notchaoxing.com")
        jar.set("unscoped", "omit")
        cookies = {c["name"]: c for c in browser_cookies(jar)}
        self.assertEqual(set(cookies), {"ticket", "host"})
        self.assertEqual(
            cookies["ticket"],
            {
                "name": "ticket",
                "value": "fixture",
                "domain": ".chaoxing.com",
                "path": "/course",
                "secure": True,
                "httpOnly": True,
                "sameSite": "Strict",
                "expires": end,
            },
        )
        self.assertEqual(cookies["host"]["domain"], "i.chaoxing.com")
        self.assertFalse(cookies["host"]["httpOnly"])
