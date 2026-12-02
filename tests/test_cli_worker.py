import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from api.queue_worker import CliStudyManager, database
from tests.test_webui import COURSE
from webui_catalog import Catalog, CatalogError
from webui_settings import defaults

# Only the upstream reads are replaced. The child executes the real CLI entry point,
# scheduler, control loop and chapter handler without contacting a course.
OFFLINE_SITE = """
import sys
if sys.argv[1:2] == ["--queue-worker"]:
    import os, time
    from pathlib import Path
    from webui_catalog import Catalog
    from api.run_history import RunHistory
    import webui_study
    root = Path(os.environ["CX_FIXTURE_DIR"])
    def contents(self, key):
        assert self.http.cookies.get("example") == "private-fixture-cookie"
        return [dict(id=i, title=i, visited=True, locked=False, url="fixture") for i in ("one","two")]
    def cards(self, course, chapter, **kwargs):
        (root / "entered").write_text(chapter)
        while not (root / "release").exists():
            time.sleep(.02)
        yield [], {}
    Catalog.contents = contents
    Catalog.cards = cards
    webui_study.RunHistory = lambda total, **kw: RunHistory(total, root / "history", **kw)
"""


class CliWorkerTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.temp / "queue"
        self.manager = CliStudyManager(self.store)
        self.catalog = Catalog()
        self.addCleanup(self.catalog.http.close)
        self.catalog.owner = "fixture-owner"
        self.catalog.courses["course"] = COURSE
        self.catalog.http.cookies.set(
            "example", "private-fixture-cookie", domain=".example.test"
        )
        self.cfg = defaults()
        self.cfg["study"]["mode"] = "script"
        self.cfg["tiku"]["key"] = "private-fixture-key"
        self.cfg.update(start_chapter="one", only_chapter=True)
        (self.temp / "sitecustomize.py").write_text(OFFLINE_SITE, encoding="utf8")
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "INVOCATION_ID": "",
                    "CX_FIXTURE_DIR": str(self.temp),
                    "PYTHONPATH": os.pathsep.join(
                        [str(self.temp), str(Path(__file__).resolve().parents[1])]
                    ),
                },
            )
        )

    def wait_for(self, condition):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.05)
        self.fail("CLI worker did not reach the expected state")

    def test_other_webui_instance_recovers_and_controls_the_same_cli_process(self):
        state = self.manager.start(self.catalog, ["course"], self.cfg)
        current = CliStudyManager(self.store).current(self.catalog.owner)
        self.addCleanup(lambda: (self.temp / "release").touch())
        self.assertIsNone(self.manager.current("another-owner"))
        self.wait_for(
            lambda: (
                (self.temp / "entered").exists() and current.snapshot().get("workerPid")
            )
        )
        self.assertEqual(current.id, state["id"])
        self.assertNotEqual(current.snapshot()["workerPid"], os.getpid())
        self.assertEqual(current.snapshot()["courses"], ["course"])
        self.assertEqual((self.temp / "entered").read_text(), "one")
        with self.assertRaises(CatalogError):
            self.manager.start(self.catalog, ["course"], self.cfg)
        current.control("pause")
        self.assertEqual(current.snapshot()["state"], "paused")
        current.control("resume")
        self.assertEqual(current.snapshot()["state"], "running")
        (self.temp / "release").touch()
        self.wait_for(lambda: current.snapshot()["state"] == "finished")
        self.assertEqual(
            (current.snapshot()["total"], current.snapshot()["processed"]), (1, 1)
        )
        self.assertFalse(current.snapshot()["lanes"])
        for file in self.store.rglob("*"):
            if file.is_file():
                self.assertNotIn(b"private-fixture", file.read_bytes())

    def test_orphaned_start_is_reclaimed_but_a_live_lease_is_not(self):
        with patch("api.queue_worker.launch"):
            state = self.manager.start(self.catalog, ["course"], self.cfg)
        current = self.manager.current(self.catalog.owner)
        with database(current.folder) as db:
            db.execute("UPDATE job SET seen=0")
        lease = sqlite3.connect(current.folder / "worker.lock")
        try:
            lease.execute("BEGIN EXCLUSIVE")
            self.assertEqual(current.snapshot()["state"], "running")
        finally:
            lease.close()
        self.assertEqual(current.snapshot()["state"], "failed")
        with patch("api.queue_worker.launch"):
            next_state = self.manager.start(self.catalog, ["course"], self.cfg)
        self.assertNotEqual(state["id"], next_state["id"])
        with self.assertRaises(CatalogError):
            current.control("stop")
