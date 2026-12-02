"""Discover local question sources and inspect configured model catalogues."""

import hashlib
from urllib.parse import urlsplit

import requests

from webui_catalog import CatalogError
from webui_github_bank import DATA_FILE, DIGEST

OLLAMA = "http://127.0.0.1:11434"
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
    try:
        with requests.Session() as http:
            http.trust_env = False
            response = http.get(
                OLLAMA + "/api/tags", timeout=(1, 2), allow_redirects=False
            )
            response.raise_for_status()
            models = response.json()["models"]
            if not isinstance(models, list):
                raise ValueError
            local = sorted(
                {
                    m["name"]
                    for m in models
                    if isinstance(m, dict)
                    and isinstance(m.get("name"), str)
                    and m["name"]
                }
            )
        ollama = {"status": "connected", "models": local, "endpoint": OLLAMA + "/v1"}
    except (requests.RequestException, ValueError, TypeError, KeyError):
        ollama = {"status": "unavailable", "models": []}
    return {"sources": sources, "ollama": ollama}


def model_catalog(fields, provider):
    if provider == "AI":
        endpoint, key = fields["endpoint"], fields["key"]
    elif provider == "SiliconFlow":
        endpoint, key = fields["siliconflow_endpoint"], fields["siliconflow_key"]
    else:
        raise CatalogError("请选择支持模型列表的 Provider。", 400)
    if not endpoint or not key:
        raise CatalogError("请先保存此 Provider 的地址和密钥。", 400)
    base = urlsplit(endpoint)
    if base.query or base.fragment or base.username or base.password:
        raise CatalogError("模型服务地址需要使用 API 基础路径。", 400)
    url = endpoint.rstrip("/").removesuffix("/chat/completions") + "/models"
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
        raise CatalogError("无法读取模型列表，请核对已保存的服务地址和凭据。") from exc
