import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from webui_github_bank import make_index
from webui_settings import answer_service, defaults, load, save


class CourseQuizTest(unittest.TestCase):
    def test_course_overrides_inherit_global_fields_and_reset(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        save("fixture", {"tiku": {"key": "fixture-key"}}, folder)
        result = save(
            "fixture",
            {"tiku": {"provider": "GitHubWeBan", "submit": "true", "cover_rate": "1"}},
            folder,
            "safety",
        )
        self.assertEqual(result["settings"]["tiku"]["key"], "")
        save("fixture", {"tiku": {"delay": "3", "key": "rotated"}}, folder)
        self.assertEqual(load("fixture", folder, "safety")["tiku"]["key"], "rotated")
        self.assertEqual(load("fixture", folder, "another")["tiku"]["submit"], "false")
        self.assertEqual(
            load("another", folder, "safety")["tiku"]["provider"], "TikuManual"
        )
        self.assertEqual(load("fixture", folder, "safety")["tiku"]["delay"], "3")
        save("fixture", {"inherit": True}, folder, "safety")
        self.assertEqual(load("fixture", folder, "safety")["tiku"]["submit"], "false")

    def test_exact_bank_matches_shuffled_options_and_rejects_conflicts(self):
        def row(kind, correct):
            return {
                "type": kind,
                "optionList": [{"content": c, "isCorrect": 1} for c in correct],
            }

        index = make_index(
            {
                "例题": row(2, ["乙", "丙"]),
                "重复": row(1, ["甲"]),
                "重 复": row(1, ["乙"]),
            }
        )
        with patch("webui_github_bank.load_index", return_value=index):
            bank = answer_service(
                {**defaults()["tiku"], "provider": "GitHubWeBan,TikuManual"}
            )
            q = {
                "title": "3\n【多选题】\n例题",
                "type": "multiple",
                "options": "A. 丙\nB. 甲\nC. 乙",
            }
            self.assertEqual(
                bank.query_all([q, {**q, "options": "A 甲\nB 乙\nC 丙"}]), ["AC", "BC"]
            )
            self.assertEqual(
                bank.query_all(
                    [
                        {**q, "type": "single"},
                        {**q, "options": "A 甲\nB 乙"},
                        {**q, "title": "重复", "type": "single"},
                    ]
                ),
                [None, None, None],
            )


class CourseSettingsAPITest(unittest.TestCase):
    def test_only_owned_course_can_override_submission_and_start_receives_it(self):
        from unittest.mock import Mock

        from tests.test_webui import COURSE, HEADERS
        from webui_server import create_app

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        manager = Mock()
        manager.start.return_value = {"state": "running"}
        client = create_app(study_manager=manager, profile_folder=folder).test_client()
        with (
            patch("webui_catalog.use_cookies", return_value={"_uid": "fixture"}),
            patch("webui_catalog.Chaoxing.get_course_list", return_value=[COURSE]),
        ):
            client.post("/api/connect", json={"mode": "local"}, headers=HEADERS)
        route = "/api/courses/12-21/quiz-settings"
        self.assertEqual(
            client.get("/api/courses/other/quiz-settings", headers=HEADERS).status_code,
            404,
        )
        for path, value in [
            (
                route,
                {
                    "tiku": {
                        "provider": "GitHubWeBan",
                        "submit": "true",
                        "cover_rate": "1",
                    }
                },
            ),
            ("/api/study/settings", {"study": {"chapter_workers": "2"}}),
        ]:
            self.assertEqual(
                client.post(path, json=value, headers=HEADERS).status_code, 200
            )
        global_settings = client.get("/api/study/settings", headers=HEADERS).json
        self.assertEqual(global_settings["settings"]["tiku"]["submit"], "false")
        self.assertEqual(global_settings["courseQuiz"]["12-21"]["submit"], "true")
        self.assertEqual(
            client.post(
                "/api/study", json={"courses": ["12-21"]}, headers=HEADERS
            ).status_code,
            201,
        )
        cfg = manager.start.call_args.args[-1]
        self.assertEqual(
            (cfg["tiku"]["submit"], cfg["course_quiz"]["12-21"]["submit"]),
            ("false", "true"),
        )
        self.assertEqual(cfg["study"]["chapter_workers"], "2")
        self.assertFalse(
            client.post(route, json={"inherit": True}, headers=HEADERS).json[
                "overridden"
            ]
        )
