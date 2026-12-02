"""Launch a CLI study worker and exchange account-scoped status and controls."""

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from http.cookiejar import Cookie
from pathlib import Path
from threading import Thread

from webui_catalog import Catalog, CatalogError
from webui_study import DONE, StudyManager, Task

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def database(folder):
    with closing(sqlite3.connect(folder / "queue.sqlite", timeout=5)) as db, db:
        yield db


def snapshot_row(db):
    row = db.execute("SELECT snapshot FROM job WHERE slot=1").fetchone()
    return json.loads(row[0]) if row else None


def publish(db, snapshot):
    db.execute(
        "UPDATE job SET snapshot=?, seen=? WHERE id=?",
        (json.dumps(snapshot, ensure_ascii=False), time.time(), snapshot["id"]),
    )


def interrupted(state, message):
    state.update(
        state="failed",
        current="",
        lanes=[],
        holds=[],
        playback=None,
        quiz=None,
        detail=message,
        events=(state["events"] + [message])[-60:],
    )


def worker_alive(folder):
    with closing(sqlite3.connect(folder / "worker.lock", timeout=0)) as lease:
        try:
            lease.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            return True
    return False


def check_worker(db, folder):
    state = snapshot_row(db)
    if not state or state["state"] in DONE:
        return state
    (seen,) = db.execute("SELECT seen FROM job WHERE slot=1").fetchone()
    if time.time() - seen > 30 and not worker_alive(folder):
        interrupted(state, "CLI 工作进程已退出。")
        publish(db, state)
    return state


class WorkerTask:
    def __init__(self, folder, task_id):
        self.folder = folder
        self.id = task_id

    def snapshot(self):
        with database(self.folder) as db:
            db.execute("BEGIN IMMEDIATE")
            state = check_worker(db, self.folder)
            if not state or state["id"] != self.id:
                raise CatalogError("任务已更换。", 409)
            return state

    def control(self, op, lane=None, current=None):
        if op not in {"stop", "pause", "resume", "skip"}:
            raise CatalogError("未知的任务操作。", 400)
        with database(self.folder) as db:
            db.execute("BEGIN IMMEDIATE")
            state = check_worker(db, self.folder)
            if not state or state["id"] != self.id or state["state"] in DONE:
                raise CatalogError("此任务已结束或已更换。", 409)
            seq = db.execute(
                "INSERT INTO commands(job,op,lane,current) VALUES(?,?,?,?)",
                (self.id, op, lane, current),
            ).lastrowid
        until = time.monotonic() + 8
        while time.monotonic() < until:
            with database(self.folder) as db:
                row = db.execute(
                    "SELECT result FROM commands WHERE seq=? AND job=?", (seq, self.id)
                ).fetchone()
                if not row:
                    raise CatalogError("任务已更换。", 409)
                if row[0] is not None:
                    if row[0]:
                        raise CatalogError(row[0], 409)
                    return
                state = snapshot_row(db)
                if state["id"] != self.id or state["state"] in DONE:
                    raise CatalogError("任务已结束。", 409)
            time.sleep(0.08)
        raise CatalogError("尚未收到 CLI 的操作回执，请刷新任务状态。", 504)

    def skip_lane(self, lane_id, current):
        self.control("skip", lane=lane_id, current=current)


class CliStudyManager:
    def __init__(self, folder=ROOT / "saves" / "cli-queue"):
        self.folder = Path(folder).resolve()

    def owner_folder(self, owner):
        return self.folder / hashlib.sha256(owner.encode()).hexdigest()

    def current(self, owner):
        folder = self.owner_folder(owner)
        if not (folder / "queue.sqlite").exists():
            return None
        with database(folder) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='job'"
            ).fetchone():
                return None
            row = db.execute("SELECT id FROM job WHERE slot=1").fetchone()
        return WorkerTask(folder, row[0]) if row else None

    def start(self, catalog, keys, config):
        if (
            not isinstance(keys, list)
            or not keys
            or not all(isinstance(k, str) and k in catalog.courses for k in keys)
        ):
            raise CatalogError("请选择当前账号的课程。", 400)
        folder = self.owner_folder(catalog.owner)
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        keys = list(dict.fromkeys(keys))
        state = Task(config["study"]["mode"]).snapshot()
        state.update(
            engine="cli",
            courses=keys,
            startChapter=config.get("start_chapter"),
            detail="正在启动 CLI 工作进程",
        )
        with database(folder) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS job(slot INTEGER PRIMARY KEY, id TEXT, snapshot TEXT, seen REAL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS commands(seq INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT, op TEXT, lane TEXT, current TEXT, result TEXT)"
            )
            old = check_worker(db, folder)
            if old and old["state"] not in DONE:
                raise CatalogError("当前账号已有学习任务。", 409)
            db.execute("DELETE FROM commands")
            db.execute(
                "INSERT OR REPLACE INTO job VALUES(1,?,?,?)",
                (state["id"], json.dumps(state, ensure_ascii=False), time.time()),
            )
        payload = {
            "folder": str(folder),
            "id": state["id"],
            "owner": catalog.owner,
            "courses": {k: catalog.courses[k] for k in keys},
            "config": config,
            "cookies": [vars(cookie) for cookie in catalog.http.cookies],
        }
        try:
            launch(payload)
        except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
            interrupted(state, "无法启动 CLI 工作进程。")
            with database(folder) as db:
                publish(db, state)
            raise CatalogError(state["detail"]) from exc
        return state


def launch(payload):
    argv = [sys.executable, str(ROOT / "main.py"), "--queue-worker"]
    data = json.dumps(payload, ensure_ascii=False).encode("utf8")
    if (
        sys.platform == "linux"
        and os.environ.get("INVOCATION_ID")
        and shutil.which("systemd-run")
    ):
        # No waiting systemd-run helper in the web service's control group.
        # The private socket carries cookies and provider keys just once.
        with tempfile.TemporaryDirectory(
            prefix="cx-job-", dir=os.environ.get("XDG_RUNTIME_DIR")
        ) as temp:
            path = str(Path(temp) / "bootstrap")
            with socket.socket(socket.AF_UNIX) as listener:
                listener.settimeout(20)
                listener.bind(path)
                listener.listen(1)
                subprocess.run(
                    [
                        "systemd-run",
                        "--user",
                        "--quiet",
                        "--collect",
                        "--service-type=exec",
                        "--working-directory=" + str(ROOT),
                        "--unit=chaoxing-job-" + payload["id"],
                        *argv,
                        path,
                    ],
                    check=True,
                    timeout=20,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                conn, _ = listener.accept()
                with conn:
                    conn.settimeout(20)
                    conn.sendall(data)
        return
    proc = subprocess.Popen(
        argv,
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name == "posix",
    )

    def reap():
        code = proc.wait()
        if code:
            with database(payload_folder) as db:
                db.execute("BEGIN IMMEDIATE")
                state = snapshot_row(db)
                if (
                    state
                    and state["id"] == task_id
                    and state["state"] not in DONE
                    and not worker_alive(payload_folder)
                ):
                    interrupted(state, f"CLI 工作进程已退出（退出码 {code}）。")
                    publish(db, state)

    payload_folder, task_id = Path(payload["folder"]), payload["id"]
    Thread(target=reap, daemon=True).start()
    with proc.stdin:
        proc.stdin.write(data)


def worker_main(bootstrap_socket=None):
    if bootstrap_socket is None:
        payload = json.load(sys.stdin.buffer)
    else:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(20)
            conn.connect(bootstrap_socket)
            with conn.makefile("rb") as stream:
                payload = json.load(stream)
    folder = Path(payload["folder"])
    with closing(sqlite3.connect(folder / "worker.lock", timeout=5)) as lease:
        lease.execute("BEGIN EXCLUSIVE")
        with database(folder) as db:
            state = snapshot_row(db)
        if not state or state["id"] != payload["id"] or state["state"] in DONE:
            return
        catalog = Catalog()
        catalog.owner = payload["owner"]
        catalog.courses = payload["courses"]
        for values in payload["cookies"]:
            values["rest"] = values.pop("_rest")
            catalog.http.cookies.set_cookie(Cookie(**values))
        manager = StudyManager()
        try:
            config = {**payload["config"], "history_source": "cli"}
            manager.start(catalog, list(catalog.courses), config, task_id=state["id"])
        finally:
            catalog.http.close()
        task = manager.current(catalog.owner)
        metadata = {
            "engine": "cli",
            "courses": list(catalog.courses),
            "workerPid": os.getpid(),
            "startChapter": config.get("start_chapter"),
        }
        last = None
        heartbeat = 0
        while True:
            with database(folder) as db:
                commands = db.execute(
                    "SELECT seq,op,lane,current FROM commands WHERE job=? AND result IS NULL ORDER BY seq",
                    (task.id,),
                ).fetchall()
                for seq, op, lane, current in commands:
                    error = ""
                    try:
                        if lane:
                            task.skip_lane(lane, current)
                        else:
                            task.control(op)
                    except CatalogError as exc:
                        error = str(exc)
                    db.execute("UPDATE commands SET result=? WHERE seq=?", (error, seq))
                state = {**task.snapshot(), **metadata}
                if commands or state != last or time.monotonic() >= heartbeat:
                    publish(db, state)
                    last, heartbeat = state, time.monotonic() + 5
            if state["state"] in DONE:
                break
            time.sleep(0.15)
    task.worker_thread.join()
    with database(folder) as db:
        publish(db, {**task.snapshot(), **metadata})
