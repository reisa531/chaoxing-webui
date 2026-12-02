"""Local chapter progress snapshots for the WebUI."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock, get_ident
from uuid import uuid4

from api.logger import logger

RUNS = Path("saves/webui-runs")


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


class RunHistory:
    def __init__(self, total, folder=RUNS, *, source="cli", run_id=None):
        self.lock = Lock()
        self.path = folder / f"{run_id or uuid4().hex}.json"
        self.available = True
        self.state = {
            "id": self.path.stem,
            "source": source,
            "pid": os.getpid(),
            "started": now(),
            "status": "running",
            "total": total,
            "success": 0,
            "failed": 0,
            "skipped": 0,
            "pending": 0,
            "active": {},
            "events": [],
        }
        self.write()

    def write(self):
        if not self.available:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf8")
            tmp.replace(self.path)
        except OSError as exc:
            self.available = False
            logger.warning("无法保存本地章节运行记录: {}", exc)

    def studying(self, course, chapter, *, lane=None):
        with self.lock:
            self.state["active"][lane or str(get_ident())] = {
                "course": course,
                "chapter": chapter,
            }
            self.write()

    def retrying(self):
        with self.lock:
            self.state["active"].pop(str(get_ident()), None)
            self.write()

    def record(self, course, chapter, outcome, *, reason=None, lane=None):
        with self.lock:
            self.state["active"].pop(lane or str(get_ident()), None)
            self.state[outcome] += 1
            self.state["events"].append(
                {
                    "time": now(),
                    "course": course,
                    "chapter": chapter,
                    "outcome": outcome,
                    **({"reason": reason} if reason else {}),
                }
            )
            self.state["events"] = self.state["events"][-100:]
            self.write()

    def finish(self, status):
        with self.lock:
            self.state.update(status=status, ended=now(), active={})
            self.write()


def recent_runs(folder=RUNS):
    runs = []
    for path in sorted(
        folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True
    )[:30]:
        try:
            item = json.loads(path.read_text(encoding="utf8"))
            if item["status"] == "running" and os.name == "posix":
                try:
                    os.kill(item["pid"], 0)
                except ProcessLookupError:
                    item["status"] = "interrupted"
                except PermissionError:
                    pass
            item["active"] = (
                list(item.get("active", {}).values())
                if item["status"] == "running"
                else []
            )
            item.pop("pid", None)
            runs.append(item)
        except (OSError, ValueError, KeyError):
            continue
    return runs
