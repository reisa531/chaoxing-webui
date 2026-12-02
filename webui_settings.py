"""Account-scoped preferences for the local study workspace."""

import configparser
import json
import os
import tempfile
from hashlib import sha256
from pathlib import Path
from threading import RLock
from urllib.parse import urlparse

from api.answer import PROVIDER_REGISTRY, Tiku
from api.notification import NotificationFactory
from webui_catalog import CatalogError
from webui_github_bank import GitHubWeBan, OptionAwareChain
from webui_providers import MODEL_CONNECTIONS, connection_changed, model_base

PROFILES = Path("saves/webui-settings")
TEMPLATE = Path(__file__).with_name("config_template.ini")
LOCK = RLock()
SECRETS = {
    "tokens",
    "key",
    "siliconflow_key",
    "go_authorization",
    "url",
    "http_proxy",
    "tg_chat_id",
}
STUDY = {
    "mode": "quiet",
    "speed": "1",
    "jobs": "1",
    "chapter_workers": "1",
    "notopen_action": "ask",
    "retry_interval": "1",
    "work_redo_enabled": "false",
    "work_max_retries": "1",
    "check_sign": "false",
    "verbose": "false",
    "notify_background": "false",
    "media": "true",
    "quiz": "true",
}
NUMBERS = {
    "speed": (1, 2),
    "jobs": (1, 8),
    "chapter_workers": (1, 8),
    "retry_interval": (0, 60),
    "work_max_retries": (0, 10),
    "cover_rate": (0, 1),
    "delay": (0, 60),
    "min_interval_seconds": (0, 120),
    "go_min_interval": (0, 60),
    "go_retry_times": (0, 10),
    "go_retry_backoff": (1, 10),
    "likeapi_retry_times": (0, 10),
}
INTEGERS = {
    "chapter_workers",
    "jobs",
    "work_max_retries",
    "min_interval_seconds",
    "go_retry_times",
    "likeapi_retry_times",
}
NOTICES = {"", "Qmsg", "Bark", "Telegram", "ServerChan"}


def defaults():
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(TEMPLATE, encoding="utf8")
    bank = dict(ini["tiku"])
    bank["provider"] = "TikuManual"
    bank["wait_for_receipt"] = "false"
    return {
        "study": dict(STUDY),
        "tiku": bank,
        "notification": {"provider": "", "url": "", "tg_chat_id": ""},
    }


def course_path(owner, course, folder):
    return folder / owner / (sha256(course.encode()).hexdigest() + ".json")


def overrides(owner, course, folder):
    path = course_path(owner, course, folder)
    return json.loads(path.read_text(encoding="utf8")) if path.exists() else {}


def load(owner, folder=PROFILES, course=None):
    value = defaults()
    path = folder / (owner + ".json")
    if path.exists():
        for section, fields in json.loads(path.read_text(encoding="utf8")).items():
            value[section].update(fields)
    if course is not None:
        local = overrides(owner, course, folder)
        fields = value["tiku"]
        for provider, connection in MODEL_CONNECTIONS.items():
            secret = connection[1]
            if secret not in local and connection_changed(fields, local, provider):
                fields[secret] = ""
        fields.update(local)
    return value


def public(value):
    masked = {s: dict(v) for s, v in value.items()}
    saved = []
    for section, fields in masked.items():
        for key in fields.keys() & SECRETS:
            if fields[key]:
                saved.append(section + "." + key)
            fields[key] = ""
    return {"settings": masked, "saved": saved}


def save(owner, patch, folder=PROFILES, course=None):
    with LOCK:
        cfg = load(owner, folder, course)
        if course is not None:
            path = course_path(owner, course, folder)
            if patch == {"inherit": True}:
                path.unlink(missing_ok=True)
                return public(load(owner, folder))
            if not isinstance(patch, dict) or set(patch) - {"tiku"}:
                raise CatalogError("课程设置仅支持题库与测验。", 400)
        else:
            path = folder / (owner + ".json")
        if not isinstance(patch, dict):
            raise CatalogError("设置格式错误。", 400)
        original = dict(cfg["tiku"])
        for section, fields in patch.items():
            if section not in cfg or not isinstance(fields, dict):
                raise CatalogError("未知设置分组。", 400)
            for key, value in fields.items():
                if (
                    key not in cfg[section]
                    or not isinstance(value, str)
                    or len(value) > 4096
                ):
                    raise CatalogError("设置字段无效。", 400)
                cfg[section][key] = value.strip()
        edits = {k: cfg["tiku"][k] for k in patch.get("tiku", {})}
        for provider, connection in MODEL_CONNECTIONS.items():
            secret = connection[1]
            if (
                secret not in edits
                and original[secret]
                and connection_changed(original, edits, provider)
            ):
                raise CatalogError(
                    "地址或代理已更换，请填写新连接的 API Key，或清除旧密钥。", 400
                )
        validate(cfg)
        data = cfg
        if course is not None:
            data = {**overrides(owner, course, folder), **edits}
            # A course-specific key stays with the destination it was entered for.
            for address, secret, *proxy in MODEL_CONNECTIONS.values():
                if edits.get(secret):
                    for name in (address, *proxy):
                        data[name] = cfg["tiku"][name]
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf8", dir=path.parent, delete=False
        ) as f:
            try:
                json.dump(data, f, ensure_ascii=False)
                f.close()
                os.replace(f.name, path)
            finally:
                Path(f.name).unlink(missing_ok=True)
        return public(cfg)


def validate(cfg):
    base = defaults()
    for section, fields in cfg.items():
        for k, v in fields.items():
            if base[section].get(k) in ("true", "false") and v not in ("true", "false"):
                raise CatalogError(f"{k} 请选择开或关。", 400)
            if k in NUMBERS:
                try:
                    n = int(v) if k in INTEGERS else float(v)
                except ValueError:
                    n = float("nan")
                low, high = NUMBERS[k]
                if not low <= n <= high:
                    raise CatalogError(f"{k} 的有效范围为 {low} 到 {high}。", 400)
    providers = [v.strip() for v in cfg["tiku"]["provider"].split(",") if v.strip()]
    if (
        any(v not in PROVIDER_REGISTRY and v != "GitHubWeBan" for v in providers)
        or cfg["notification"]["provider"] not in NOTICES
    ):
        raise CatalogError("请选择列表中的服务。", 400)
    if cfg["study"]["notopen_action"] not in ("ask", "retry", "continue"):
        raise CatalogError("未开放章节的处理方式无效。", 400)
    if cfg["study"]["mode"] not in ("quiet", "script", "desktop"):
        raise CatalogError("请选择列表中的学习模式。", 400)
    for section, key in (
        ("notification", "url"),
        ("tiku", "url"),
        ("tiku", "endpoint"),
        ("tiku", "siliconflow_endpoint"),
    ):
        url = cfg[section][key]
        if url and (
            urlparse(url).scheme not in ("http", "https") or not urlparse(url).hostname
        ):
            raise CatalogError(f"{key} 需要完整的 HTTP 地址。", 400)


def answer_service(fields):
    conf = dict(fields)
    providers = [
        p.strip()
        for p in conf["provider"].split(",")
        if p.strip() and p.strip() != "TikuManual"
    ]
    if not providers:
        return None
    conf["provider"] = ",".join(providers)
    if "AI" in providers:
        conf["endpoint"] = model_base(conf["endpoint"])
    if "SiliconFlow" in providers and conf["siliconflow_endpoint"]:
        conf["siliconflow_endpoint"] = (
            model_base(conf["siliconflow_endpoint"]) + "/chat/completions"
        )
    if "GitHubWeBan" in providers:
        chain = [
            GitHubWeBan(conf)
            if name == "GitHubWeBan"
            else Tiku.get_tiku_from_config({**conf, "provider": name})
            for name in providers
        ]
        service = OptionAwareChain(chain) if len(chain) > 1 else chain[0]
        service.config_set(conf)
    else:
        service = Tiku.get_tiku_from_config(conf)
    service.init_tiku()
    if service.DISABLE:
        raise CatalogError("题库未能初始化，请检查服务地址和密钥。", 400)
    return service


def notify(fields, message):
    if fields["provider"]:
        service = NotificationFactory.create_service(fields)
        service.send(message)


def import_cli(
    owner, folder=PROFILES, source=Path("config.ini"), *, content=None, catalog=None
):
    from main import str_to_bool

    parser = configparser.ConfigParser(interpolation=None)
    try:
        if content is not None:
            if not isinstance(content, str) or not content.strip():
                raise CatalogError("配置文件为空。", 400)
            parser.read_string(content.lstrip("\ufeff"))
        elif not parser.read(source, encoding="utf-8-sig"):
            raise CatalogError("本机没有 config.ini。", 404)
    except (configparser.Error, UnicodeError) as exc:
        raise CatalogError("命令行配置文件格式无效。", 400) from exc
    supported = defaults()
    patch = {}
    for section, original in (
        ("study", "common"),
        ("tiku", "tiku"),
        ("notification", "notification"),
    ):
        if parser.has_section(original):
            patch[section] = {
                k: v for k, v in parser[original].items() if k in supported[section]
            }
    if parser.has_option("common", "auto_sign"):
        patch["study"]["check_sign"] = parser["common"]["auto_sign"]
    if parser.has_option("common", "jobs"):
        patch["study"]["chapter_workers"] = patch["study"].pop("jobs")
    for section, fields in patch.items():
        for k, v in fields.items():
            if supported[section][k] in ("true", "false"):
                fields[k] = "true" if str_to_bool(v) else "false"
    selection = None
    ids = parser.get("common", "course_list", fallback="").strip()
    if ids and catalog is not None:
        selection = catalog.select_courses(ids)
    if not any(patch.values()) and selection is None:
        raise CatalogError("INI 中没有可导入的学习、题库或通知设置。", 400)
    result = save(owner, patch, folder)
    notices = []
    if patch.get("study", {}).get("check_sign") == "true":
        notices.append("已启用签到活动检查，签到请在官网完成。")
    if str_to_bool(parser.get("common", "add_learning_count", fallback="false")):
        notices.append("网页可从目录重读章节，INI 的目标访问次数不执行。")
    result["importNotes"] = notices
    if selection is not None:
        result["selectedCourses"] = selection
    return result
