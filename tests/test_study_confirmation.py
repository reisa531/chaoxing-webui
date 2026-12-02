import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from webui_catalog import Catalog, CatalogError
from webui_providers import discover, model_catalog
from webui_settings import defaults
from webui_study import NeedsAttention, Stopped, Task, run


class ConfirmationTest(unittest.TestCase):
    def test_successor_waits_for_authoritative_receipt_without_resubmitting(self):
        cfg = defaults()
        cfg["study"]["chapter_workers"] = "4"
        cfg["tiku"].update(submit="true", wait_for_receipt="true")
        catalog = Catalog()
        self.addCleanup(catalog.http.close)
        catalog.courses["course"] = {"title": "Course"}
        points = [
            dict(id=n, title=n, locked=False, visited=False, url="fixture")
            for n in ["a", "b"]
        ]
        for stop in (True, False):
            with self.subTest(stop=stop):
                task = Task("quiet")
                task.lookup = lambda fn: fn()
                visits, checks = [], []

                def visit(page, chapter, lane, bank, config):
                    visits.append(chapter["id"])
                    lane.expect_quiz = True
                    if chapter["id"] == "a":
                        raise NeedsAttention("提交尚未确认")

                def confirmed(key, chapter, *, expect_quiz):
                    self.assertTrue(expect_quiz)
                    checks.append(chapter)
                    return checks.count(chapter) > 1 or chapter == "b"

                def wait(seconds):
                    self.assertEqual(seconds, 30)
                    self.assertEqual(visits, ["a"])
                    self.assertEqual(task.snapshot()["holds"][0]["chapter"], "a")
                    self.assertEqual(task.processed, 0)
                    with self.assertRaises(CatalogError):
                        task.control("skip")
                    if stop:
                        task.control("stop")

                task.delay = wait
                with (
                    patch.object(Catalog, "contents", return_value=points),
                    patch.object(Catalog, "chapter_confirmed", side_effect=confirmed),
                    patch("webui_study.study_page", return_value=nullcontext(object())),
                    patch("webui_study.study_chapter", side_effect=visit),
                    patch("webui_study.RunHistory"),
                ):
                    if stop:
                        with self.assertRaises(Stopped):
                            run(task, catalog, ["course"], cfg)
                        self.assertEqual(visits, ["a"])
                    else:
                        run(task, catalog, ["course"], cfg)
                        self.assertEqual(visits, ["a", "b"])
                        self.assertEqual(task.processed, 2)
                    self.assertFalse(task.snapshot()["holds"])

    def test_explicit_submission_acknowledges_the_chapter_immediately(self):
        from webui_study import run_chapter

        c = Catalog()
        self.addCleanup(c.http.close)
        c.courses["k"] = {"title": "C"}
        task = Task("quiet")
        cfg = defaults()
        cfg["tiku"].update(submit="true", wait_for_receipt="true")
        point = {
            "id": "1",
            "url": "fixture",
            "title": "A",
            "locked": False,
            "visited": False,
        }

        def submit(page, chapter, task, bank, config):
            task.expect_quiz = task.submitted = True

        with (
            patch("webui_study.study_chapter", side_effect=submit),
            patch(
                "webui_study.await_confirmation",
                side_effect=AssertionError("Duplicate receipt lookup"),
            ),
        ):
            run_chapter(task, c, object(), "k", point, None, cfg, Mock())
        self.assertEqual(task.processed, 1)

    def test_catalog_and_every_work_card_must_agree(self):
        c = Catalog()
        self.addCleanup(c.http.close)
        c.courses["k"] = {}
        c.contents = Mock(
            return_value=[
                {"id": "a", "visited": True, "locked": False, "pendingCount": None}
            ]
        )
        passed = {"type": "workid", "jobid": "x", "passed": True}
        for jobs, ok in [
            ([], False),
            ([passed], True),
            ([passed, {**passed, "passed": False}], False),
            ([passed, {"type": "video"}], False),
        ]:
            c.cards = Mock(return_value=[(jobs, {})])
            self.assertEqual(c.chapter_confirmed("k", "a", expect_quiz=True), ok)
        missing = {"type": "workid", "jobid": "work-123"}
        c.cards = Mock(return_value=[([missing], {})])
        for ids, expected in [({"123"}, True), ({"987"}, False)]:
            self.assertEqual(
                c.chapter_confirmed("k", "a", expect_quiz=True, submitted_work=ids),
                expected,
            )
        c.cards = Mock(return_value=[([{**missing, "passed": False}], {})])
        self.assertFalse(
            c.chapter_confirmed("k", "a", expect_quiz=True, submitted_work={"123"})
        )
        c.contents.return_value[0]["visited"] = False
        self.assertFalse(c.chapter_confirmed("k", "a", expect_quiz=True))


class DiscoveryTest(unittest.TestCase):
    def test_only_local_discovery_and_no_secret_in_response(self):
        cfg = defaults()["tiku"]
        cfg["tokens"] = "fixture-private"
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("webui_providers.DATA_FILE", Path(folder) / "missing"),
            patch("webui_providers.requests.Session") as factory,
        ):
            result = discover(cfg)
            factory.assert_not_called()
            self.assertEqual(set(result), {"sources"})
            self.assertEqual(result["sources"]["GitHubWeBan"]["status"], "download")
            self.assertEqual(result["sources"]["TikuLike"]["status"], "configured")
            self.assertNotIn("fixture-private", str(result))

    def test_saved_endpoint_catalogue_and_redirect(self):
        cfg = {
            **defaults()["tiku"],
            "endpoint": "https://model.example/v1",
            "key": "fake",
        }
        with patch("webui_providers.requests.Session") as factory:
            get = factory.return_value.__enter__.return_value.get
            get.return_value.status_code = 200
            get.return_value.json.return_value = {
                "data": [{"id": "z"}, {"id": "a"}, {"id": "a"}]
            }
            self.assertEqual(model_catalog(cfg, "AI"), ["a", "z"])
            self.assertEqual(get.call_args.args, ("https://model.example/v1/models",))
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
            get.return_value.status_code = 302
            with self.assertRaises(CatalogError):
                model_catalog(cfg, "AI")
