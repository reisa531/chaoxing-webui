"""Serve the Ant Design workspace on the loopback interface."""

import argparse
import secrets
from pathlib import Path
from threading import Lock
from time import monotonic

import requests
from flask import Flask, jsonify, request, send_from_directory, session

from api.config import GlobalConst
from api.run_history import recent_runs
from webui_catalog import Catalog, CatalogError

ROOT = Path(__file__).resolve().parent


def create_app(catalog_factory=Catalog, history_reader=recent_runs):
    app = Flask(__name__, static_folder=None)
    app.config.update(
        SECRET_KEY=secrets.token_bytes(32),
        SESSION_COOKIE_NAME="cx_webui",
        SESSION_COOKIE_SAMESITE="Strict",
        TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
        MAX_CONTENT_LENGTH=8192,
    )
    clients = {}
    registry = Lock()

    def active():
        with registry:
            key = session.get("client")
            item = clients.get(key)
            if item and monotonic() - item["used"] <= 8 * 3600:
                item["used"] = monotonic()
                return item
            clients.pop(key, None)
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
                k for k, v in clients.items() if monotonic() - v["used"] > 8 * 3600
            ]:
                clients.pop(key)
            clients.pop(session.get("client"), None)
            key = secrets.token_urlsafe(24)
            clients[key] = {"catalog": client, "lock": Lock(), "used": monotonic()}
            session["client"] = key
        return payload(client)

    @app.post("/api/logout")
    def logout():
        with registry:
            item = clients.pop(session.pop("client", None), None)
        if item:
            with item["lock"]:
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
                        clients.pop(session.pop("client", None), None)
                    client.http.close()
                raise
            except (KeyError, IndexError, AttributeError, ValueError):
                raise CatalogError("暂时无法读取学习通返回的页面，请在原课程中查看。")

    @app.post("/api/courses/refresh")
    def refresh():
        return read("refresh")

    @app.get("/api/courses/<key>/chapters")
    def chapters(key):
        return read("contents", key)

    @app.get("/api/courses/<key>/chapters/<chapter>/review")
    def review(key, chapter):
        return read("review", key, chapter)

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
