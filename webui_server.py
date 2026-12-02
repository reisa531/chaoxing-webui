"""Serve the Ant Design workspace on the loopback interface."""

import argparse
import secrets
from pathlib import Path
from threading import Lock, Timer
from time import monotonic

import requests
from flask import Flask, jsonify, request, send_from_directory, session

import webui_settings as profiles
from api.config import GlobalConst
from api.run_history import recent_runs
from webui_browser import OFFICIAL_VIEWS, OfficialBrowser, browser_cookies
from webui_catalog import HOME, Catalog, CatalogError, chapter_url
from webui_providers import discover, model_catalog
from webui_quiz import choice_indexes
from webui_study import StudyManager

ROOT = Path(__file__).resolve().parent
SESSION_TTL = 8 * 3600


def create_app(
    catalog_factory=Catalog,
    history_reader=recent_runs,
    study_manager=None,
    profile_folder=profiles.PROFILES,
):
    app = Flask(__name__, static_folder=None)
    app.config.update(
        SECRET_KEY=secrets.token_bytes(32),
        SESSION_COOKIE_NAME="cx_webui",
        SESSION_COOKIE_SAMESITE="Strict",
        TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
        MAX_CONTENT_LENGTH=32768,
    )
    study = study_manager or StudyManager()
    clients = {}
    registry = Lock()

    def expire(key, keep_owner=None):
        item = clients.pop(key, None)
        if item:
            item["browser"].close()
            if item["timer"]:
                item["timer"].cancel()
            owner = item["catalog"].owner
            if owner != keep_owner and not any(
                other["catalog"].owner == owner for other in clients.values()
            ):
                study.stop_session(owner)

    def schedule_expiry(key, item, delay):
        def check():
            with registry:
                if clients.get(key) is item:
                    remaining = SESSION_TTL - (monotonic() - item["used"])
                    if remaining > 0:
                        schedule_expiry(key, item, remaining)
                    else:
                        expire(key)

        item["timer"] = Timer(delay, check)
        item["timer"].daemon = True
        item["timer"].start()

    def active():
        with registry:
            key = session.get("client")
            item = clients.get(key)
            if item and monotonic() - item["used"] <= SESSION_TTL:
                item["used"] = monotonic()
                return item
            expire(key)
            return None

    def payload(client):
        return {"connected": True, "owner": client.owner, "courses": client.listing()}

    @app.before_request
    def local_api():
        if request.path.startswith("/api/"):
            if request.headers.get("X-WebUI-Request") != "1":
                raise CatalogError("请从本地 WebUI 打开。", 403)
            origin = request.headers.get("Origin")
            if origin and origin != request.host_url.rstrip("/"):
                raise CatalogError("请求来源与 WebUI 不一致。", 403)

    @app.after_request
    def private_response(response):
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.errorhandler(CatalogError)
    def catalog_error(error):
        return jsonify(error=str(error)), error.status

    @app.errorhandler(413)
    def too_large(error):
        return jsonify(error="提交的内容过大，请缩短配置后重试。"), 413

    @app.errorhandler(requests.RequestException)
    def upstream_error(error):
        return jsonify(error="连接学习通失败，请检查网络后重试。"), 502

    @app.get("/api/session")
    def status():
        item = active()
        if item:
            with item["lock"]:
                return payload(item["catalog"])
        cookie_file = Path(GlobalConst.COOKIES_PATH)
        return {
            "connected": False,
            "localLogin": cookie_file.is_file() and cookie_file.stat().st_size > 0,
        }

    @app.post("/api/connect")
    def connect():
        fields = request.get_json(silent=True)
        if not isinstance(fields, dict):
            raise CatalogError("请检查登录表单。", 400)
        mode, phone, password = (
            fields.get(key, "") for key in ("mode", "phone", "password")
        )
        if not all(isinstance(value, str) for value in (mode, phone, password)):
            raise CatalogError("请检查登录表单。", 400)
        if mode == "password" and not (phone.strip() and password):
            raise CatalogError("请填写手机号和密码。", 400)
        client = catalog_factory()
        try:
            client.connect(mode, phone.strip(), password)
        except (KeyError, IndexError, AttributeError, ValueError) as exc:
            client.http.close()
            raise CatalogError(
                "无法读取学习通的登录响应，请在官方页面确认账号状态。"
            ) from exc
        except Exception:
            client.http.close()
            raise
        with registry:
            for key in [
                k for k, v in clients.items() if monotonic() - v["used"] > SESSION_TTL
            ]:
                expire(key, keep_owner=client.owner)
            expire(session.get("client"), keep_owner=client.owner)
            key = secrets.token_urlsafe(24)
            clients[key] = {
                "catalog": client,
                "lock": Lock(),
                "used": monotonic(),
                "browser": OfficialBrowser(),
                "timer": None,
            }
            session["client"] = key
        return payload(client)

    @app.post("/api/logout")
    def logout():
        with registry:
            item = clients.pop(session.pop("client", None), None)
            if item and item["timer"]:
                item["timer"].cancel()
        if item:
            closed = item["browser"].close()
            if closed:
                closed.result()
            with item["lock"]:
                study.stop_session(item["catalog"].owner)
                item["catalog"].http.close()
        return {"connected": False}

    def read(method, *args):
        item = active()
        if not item:
            raise CatalogError("请先连接学习通账号。", 401)
        with item["lock"]:
            client = item["catalog"]
            try:
                if method == "refresh":
                    client.refresh()
                    return payload(client)
                return jsonify(getattr(client, method)(*args))
            except CatalogError as exc:
                if exc.status == 401:
                    with registry:
                        expire(session.pop("client", None))
                    client.http.close()
                raise
            except (KeyError, IndexError, AttributeError, ValueError):
                raise CatalogError("暂时无法读取学习通返回的页面，请在原课程中查看。")

    @app.post("/api/courses/refresh")
    def refresh():
        return read("refresh")

    @app.post("/api/courses/select")
    def select_courses():
        fields = request.get_json(silent=True)
        return {
            "courses": connected()["catalog"].select_courses(
                fields.get("ids") if isinstance(fields, dict) else None
            )
        }

    @app.get("/api/courses/<key>/checkins")
    def checkins(key):
        return read("active_checkins", key)

    @app.get("/api/courses/<key>/chapters")
    def chapters(key):
        return read("contents", key)

    @app.get("/api/courses/<key>/chapters/<chapter>/review")
    def review(key, chapter):
        return read("review", key, chapter)

    def connected():
        item = active()
        if not item:
            raise CatalogError("请先连接学习通账号。", 401)
        return item

    @app.post("/api/official", defaults={"key": None, "chapter": None})
    @app.post("/api/courses/<key>/official", defaults={"chapter": None})
    @app.post("/api/courses/<key>/chapters/<chapter>/official")
    def open_official(key, chapter):
        item = connected()
        fields = request.get_json(silent=True)
        client = item["catalog"]
        if not isinstance(fields, dict) or fields.get("owner") != client.owner:
            raise CatalogError("工作区账号已更换，请刷新页面后再打开。", 409)
        view = fields.get("view")
        if view is not None and (
            not isinstance(view, str)
            or view not in OFFICIAL_VIEWS
            or not key
            or (view == "activities") != (chapter is None)
        ):
            raise CatalogError("请选择该课程或章节支持的官网入口。", 400)
        with item["lock"]:
            if key is None:
                url = HOME
            elif chapter is None:
                url = chapter_url(client.course(key))
            else:
                url = chapter_url(client.course_for_open_chapter(key, chapter), chapter)
            cookies = browser_cookies(client.http.cookies)
        if not any(c["name"] in ("_uid", "UID") and c["value"] for c in cookies):
            raise CatalogError("学习通登录已过期，请断开账号后重新连接。", 401)
        with registry:
            login = session["client"]
            if clients.get(login) is not item:
                raise CatalogError("登录状态已更换，请刷新工作区。", 401)
            if item["timer"] is None:
                schedule_expiry(login, item, SESSION_TTL)
        if view:
            item["browser"].open(url, cookies, view=view)
        else:
            item["browser"].open(url, cookies)
        return {"opened": True}

    @app.post("/api/courses/<key>/chapters/<chapter>/suggestions")
    def suggestions(key, chapter):
        item = connected()
        with item["lock"]:
            client = item["catalog"]
            fields = profiles.load(client.owner, profile_folder, key)["tiku"]
            questions = [
                q for q in client.review(key, chapter)["questions"]
                if not q.get("font") or (q.get("completedReview") and q.get("readable"))
            ]
        if not questions:
            return {"answers": {}, "total": 0}
        bank = profiles.answer_service(fields)
        if not bank:
            raise CatalogError("请先在学习设置中选择一个题库或模型。", 400)
        inputs = []
        for q in questions:
            text = q.get("readable", q)
            inputs.append({
                "id": q["id"], "type": q["type"], "title": text["title"],
                "options": "\n".join(text["options"]),
            })
        answers = bank.query_all(inputs, query_delay=float(fields["delay"]))
        found = {}
        for q, answer in zip(questions, answers):
            if not answer:
                continue
            readable = q.get("readable")
            if q["type"] in ("single", "multiple", "judgement"):
                choices = (readable or q)["options"] or (
                    ["正确", "错误"] if q["type"] == "judgement" else []
                )
                ids = choice_indexes(str(answer), choices, q["type"], bank)
                if not ids:
                    continue
                if readable:
                    found[q["id"]] = {**readable, "indexes": ids}
                else:
                    found[q["id"]] = (
                        [choices[i] for i in ids]
                        if q["type"] == "multiple"
                        else choices[ids[0]]
                    )
            else:
                found[q["id"]] = {**readable, "text": str(answer)} if readable else str(answer)
        return {"answers": found, "total": len(questions)}

    @app.route("/api/study/settings", methods=["GET", "POST"])
    def study_settings():
        owner = connected()["catalog"].owner
        if request.method == "POST":
            return profiles.save(owner, request.get_json(silent=True), profile_folder)
        result = profiles.public(profiles.load(owner, profile_folder))
        result["courseQuiz"] = {
            key: {
                k: fields[k]
                for k in ("provider", "cover_rate", "submit")
                if k in fields
            }
            for key in connected()["catalog"].courses
            if (fields := profiles.overrides(owner, key, profile_folder))
        }
        return result

    @app.route("/api/courses/<key>/quiz-settings", methods=["GET", "POST"])
    def course_quiz_settings(key):
        client = connected()["catalog"]
        client.course(key)
        if request.method == "POST":
            result = profiles.save(
                client.owner, request.get_json(silent=True), profile_folder, key
            )
        else:
            result = profiles.public(profiles.load(client.owner, profile_folder, key))
        result["overridden"] = bool(
            profiles.overrides(client.owner, key, profile_folder)
        )
        return result

    @app.route("/api/study/providers", methods=["GET", "POST"], defaults={"key": None})
    @app.route("/api/courses/<key>/providers", methods=["GET", "POST"])
    def provider_status(key):
        client = connected()["catalog"]
        if key is not None:
            client.course(key)
        fields = profiles.load(client.owner, profile_folder, key)["tiku"]
        provider = request.args.get("models")
        if request.method == "POST":
            draft = request.get_json(silent=True)
            if not isinstance(draft, dict):
                raise CatalogError("模型连接设置无效。", 400)
            return {"models": model_catalog(fields, provider, draft)}
        if provider is not None:
            return {"models": model_catalog(fields, provider)}
        return discover(fields)

    @app.post("/api/study/settings/import")
    def import_study_settings():
        client = connected()["catalog"]
        fields = request.get_json(silent=True)
        if (
            not isinstance(fields, dict)
            or set(fields) - {"content"}
            or ("content" in fields and not isinstance(fields["content"], str))
        ):
            raise CatalogError("请选择本机的 INI 文件。", 400)
        return profiles.import_cli(
            client.owner, profile_folder, content=fields.get("content"), catalog=client
        )

    @app.post("/api/study/chapter", endpoint="start_single_chapter")
    @app.route("/api/study", methods=["GET", "POST"])
    def study_session():
        item = connected()
        client = item["catalog"]
        if request.method == "POST":
            fields = request.get_json(silent=True)
            if not isinstance(fields, dict):
                raise CatalogError("请选择课程。", 400)
            cfg = profiles.load(client.owner, profile_folder)
            if cfg["study"]["media"] == cfg["study"]["quiz"] == "false":
                raise CatalogError("至少开启课程播放或章节测验中的一项。", 400)
            keys = fields.get("courses")
            start = fields.get("startChapter")
            single_chapter = request.endpoint == "start_single_chapter"
            if single_chapter and start is None:
                raise CatalogError("单章任务需要选择一个章节。", 400)
            if start is not None:
                if (
                    not isinstance(start, str)
                    or not start
                    or not isinstance(keys, list)
                    or len(keys) != 1
                ):
                    raise CatalogError("起始章节需要属于一门已选择的课程。", 400)
                cfg["start_chapter"] = start
                cfg["only_chapter"] = single_chapter
            if isinstance(keys, list) and all(
                isinstance(k, str) and k in client.courses for k in keys
            ):
                cfg["course_quiz"] = {
                    k: profiles.load(client.owner, profile_folder, k)["tiku"]
                    for k in set(keys)
                }
            with item["lock"]:
                return jsonify(study.start(client, fields.get("courses"), cfg)), 201
        task = study.current(client.owner)
        return jsonify(task.snapshot() if task else None)

    @app.post("/api/study/<task_id>/<op>")
    def study_action(task_id, op):
        task = study.current(connected()["catalog"].owner)
        if not task or task.id != task_id:
            raise CatalogError("找不到这个学习任务。", 404)
        task.control(op)
        return task.snapshot()

    @app.post("/api/study/<task_id>/lanes/<lane_id>/skip")
    def skip_lane(task_id, lane_id):
        task = study.current(connected()["catalog"].owner)
        if not task or task.id != task_id:
            raise CatalogError("找不到这个学习任务。", 404)
        fields = request.get_json(silent=True)
        with task.condition:
            lane = next((x for x in task.lanes if x.id == lane_id), None)
            if (
                not lane
                or not isinstance(fields, dict)
                or fields.get("current") != lane.current
                or task.state != "running"
            ):
                raise CatalogError("正在运行的章节已更换。", 409)
            lane.control("skip")
        return task.snapshot()

    @app.get("/api/runs")
    def runs():
        return jsonify(history_reader())

    @app.get("/")
    def index():
        return send_from_directory(ROOT / "webui/dist", "index.html")

    @app.get("/assets/<path:name>")
    def asset(name):
        return send_from_directory(ROOT / "webui/dist/assets", name)

    return app


if __name__ == "__main__":
    import os

    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not (ROOT / "webui/dist/index.html").is_file():
        parser.exit(
            1, "Build the frontend first: cd webui && npm ci && npm run build\n"
        )
    create_app().run(host="127.0.0.1", port=args.port, debug=False, threaded=True)
