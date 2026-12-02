"""Use the versioned public WeBan data file for local chapter question lookup."""

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from functools import lru_cache
from pathlib import Path

import requests

from api.answer import Tiku, TikuFallback
from webui_catalog import CatalogError

REVISION = "e907e6150f374fddde44baed558c23c746f70891"
DIGEST = "e217fb01e81dc1813c17c61412e9d69ff24a152113e731e0fa2743e42766ab6a"
URL = f"https://raw.githubusercontent.com/hangone/WeBan/{REVISION}/answer/answer.json"
DATA_FILE = Path("saves/question-banks") / f"weiban-{REVISION}.json"


def normalized(text):
    return "".join(unicodedata.normalize("NFKC", text).split()).casefold()


def make_index(rows):
    index = {}
    for title, row in rows.items():
        kind = {1: "single", 2: "multiple"}.get(row["type"])
        answers = frozenset(
            normalized(o["content"])
            for o in row["optionList"]
            if o.get("isCorrect") == 1
        )
        key = (normalized(title), kind)
        if (
            not kind
            or not answers
            or "" in answers
            or (kind == "single" and len(answers) != 1)
        ):
            continue
        if key in index and index[key] != answers:
            index[key] = None
        else:
            index[key] = answers
    return index


@lru_cache(maxsize=1)
def load_index():
    data = DATA_FILE.read_bytes() if DATA_FILE.exists() else b""
    if hashlib.sha256(data).hexdigest() != DIGEST:
        try:
            response = requests.get(URL, timeout=(5, 25))
            response.raise_for_status()
            data = response.content
        except requests.RequestException as exc:
            raise CatalogError(
                "GitHub 安全微伴题库下载失败，请检查网络后重试。"
            ) from exc
        if hashlib.sha256(data).hexdigest() != DIGEST:
            raise CatalogError("GitHub 题库文件校验失败。")
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=DATA_FILE.parent, delete=False) as f:
            try:
                f.write(data)
                f.close()
                os.replace(f.name, DATA_FILE)
            finally:
                Path(f.name).unlink(missing_ok=True)
    return make_index(json.loads(data))


class GitHubWeBan(Tiku):
    def __init__(self, fields):
        super().__init__()
        self.name = "GitHub 安全微伴题库"
        self.config_set(fields)
        self.index = load_index()

    def _query(self, q):
        title = re.sub(
            r"^\s*(?:\d+[.．、]?\s*)?【(?:单选题?|多选题?|single choice|multiple choice)】\s*",
            "",
            q["title"],
            flags=re.IGNORECASE,
        )
        answers = self.index.get((normalized(title), q["type"]))
        if not answers:
            return None
        choices = [
            normalized(re.sub(r"^[A-Z](?:[.．、:：)）]\s*|\s+)", "", line.strip()))
            for line in q["options"].splitlines()
        ]
        if any(choices.count(answer) != 1 for answer in answers) or len(choices) > 26:
            return None
        return "".join(
            chr(65 + i) for i, option in enumerate(choices) if option in answers
        )

    def query_all(self, q_list, query_delay=0):
        return [self._query(q) for q in q_list]


class OptionAwareChain(TikuFallback):
    def query_all(self, q_list, query_delay=0):
        # A cached letter keyed only by title cannot identify a shuffled option.
        return self._query_all(q_list, query_delay=query_delay)
