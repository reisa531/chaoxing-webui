"""Discover local question sources and inspect configured model catalogues."""

import hashlib
from urllib.parse import urlsplit

import requests

from webui_catalog import CatalogError
from webui_github_bank import DATA_FILE, DIGEST

MODEL_CONNECTIONS = {
    "AI": ("endpoint", "key", "http_proxy"),
    "SiliconFlow": ("siliconflow_endpoint", "siliconflow_key"),
}
REQUIRED = {
    "TikuYanxi": ("tokens",),
    "TikuLike": ("tokens",),
    "TikuGo": ("go_authorization",),
    "TikuAdapter": ("url",),
    "AI": ("endpoint", "model", "key"),
    "SiliconFlow": ("siliconflow_endpoint", "siliconflow_model", "siliconflow_key"),
}


def discover(fields):
    sources = {}
    for name, keys in REQUIRED.items():
        missing = [key for key in keys if not fields.get(key)]
        sources[name] = {
            "status": "missing" if missing else "configured",
            "missing": missing,
        }
    if DATA_FILE.is_file():
        valid = hashlib.sha256(DATA_FILE.read_bytes()).hexdigest() == DIGEST
        status = "verified" if valid else "invalid"
    else:
        status = "download"
    sources["GitHubWeBan"] = {"status": status}
    sources["TikuManual"] = {"status": "manual"}
    return {"sources": sources}


def model_base(endpoint):
    return (
        endpoint.strip()
        .rstrip("/")
        .removesuffix("/chat/completions")
        .removesuffix("/models")
    )


def connection_changed(saved, changes, provider):
    address, _, *proxy = MODEL_CONNECTIONS[provider]
    return (
        address in changes
        and model_base(changes[address]) != model_base(saved[address])
    ) or any(name in changes and changes[name] != saved[name] for name in proxy)


def model_catalog(fields, provider, draft=None):
    if provider not in MODEL_CONNECTIONS:
        raise CatalogError("请选择支持模型列表的 Provider。", 400)
    address, secret, *_ = MODEL_CONNECTIONS[provider]
    if draft is not None:
        if not isinstance(draft, dict) or any(
            k not in MODEL_CONNECTIONS[provider]
            or not isinstance(v, str)
            or len(v) > 4096
            for k, v in draft.items()
        ):
            raise CatalogError("模型连接设置无效。", 400)
        draft = {k: v.strip() for k, v in draft.items()}
        if (
            secret not in draft
            and fields[secret]
            and connection_changed(fields, draft, provider)
        ):
            raise CatalogError("地址或代理已更换，请填写用于此连接的 API Key。", 400)
        fields = {**fields, **draft}
    endpoint, key = fields[address], fields[secret]
    if not endpoint or not key:
        raise CatalogError("请填写此 Provider 的 API 地址和 API Key。", 400)
    try:
        base = urlsplit(endpoint)
        if (
            base.scheme not in ("http", "https")
            or not base.hostname
            or base.query
            or base.fragment
            or base.username
            or base.password
        ):
            raise ValueError
    except ValueError as exc:
        raise CatalogError(
            "模型服务地址需要使用完整的 HTTP 或 HTTPS API 基础路径。", 400
        ) from exc
    url = model_base(endpoint) + "/models"
    try:
        with requests.Session() as http:
            if provider == "AI" and fields.get("http_proxy"):
                http.proxies.update(
                    {s: fields["http_proxy"] for s in ("http", "https")}
                )
            response = http.get(
                url,
                headers={"Authorization": "Bearer " + key},
                timeout=(3, 6),
                allow_redirects=False,
            )
            if response.status_code != 200:
                raise CatalogError(f"模型列表返回 HTTP {response.status_code}。", 502)
            entries = response.json()["data"]
            if not isinstance(entries, list):
                raise ValueError
            return sorted(
                {
                    m["id"]
                    for m in entries
                    if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"]
                }
            )
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        raise CatalogError("无法读取模型列表，请核对 API 地址和密钥。") from exc
