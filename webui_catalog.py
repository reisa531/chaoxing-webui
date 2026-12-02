"""Read a signed-in user's course catalogue and practice questions."""

import base64
import re
import unicodedata
from hashlib import sha256
from urllib.parse import urlencode, urlparse

import requests
from bs4 import BeautifulSoup

from api.base import Chaoxing, login_fields
from api.cipher import AESCipher
from api.config import GlobalConst
from api.cookies import use_cookies
from api.decode import decode_course_card, decode_questions_info
from api.font_decoder import FontDecoder
from api.process import pending_sign_activities
from webui_quiz import TYPES

PORTAL = "https://mooc1.chaoxing.com"
HOME = "https://i.chaoxing.com/"


def chapter_url(course, chapter=None):
    params = {
        "courseid": course["courseId"],
        "clazzid": course["clazzId"],
        "cpi": course["cpi"],
    }
    if chapter is None:
        return (
            PORTAL
            + "/visit/stucoursemiddle?"
            + urlencode({**params, "ismooc2": 1, "v": 2})
        )
    return (
        "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse?"
        + urlencode({**params, "ut": "s"})
        + "#cur"
        + str(chapter)
    )


class CatalogError(Exception):
    def __init__(self, message, status=502):
        self.status = status
        super().__init__(message)


class CatalogSession(requests.Session):
    def request(self, method, url, **kwargs):
        response = super().request(method, url, timeout=(5, 15), **kwargs)
        if response.status_code == 401:
            raise CatalogError("登录状态已过期，请重新连接学习通。", 401)
        if response.status_code == 403:
            raise CatalogError("学习通暂未允许访问，请在官方页面完成验证后重试。", 403)
        response.raise_for_status()
        if (
            urlparse(response.url).hostname == "passport2.chaoxing.com"
            and "fanyalogin" not in url
        ):
            raise CatalogError("登录状态已过期，请重新连接学习通。", 401)
        if (
            'id="formLogin"' in response.text
            or 'name="loginform"' in response.text.lower()
        ):
            raise CatalogError("学习通要求重新登录。", 401)
        return response


class Catalog:
    def __init__(self):
        self.http = CatalogSession()
        self.http.headers.update(GlobalConst.HEADERS)
        self.courses = {}
        self.chapters = {}
        self.owner = ""

    def connect(self, mode, phone, password):
        if mode == "local":
            for name, value in use_cookies().items():
                self.http.cookies.set(
                    name,
                    value,
                    domain=".chaoxing.com",
                    path="/",
                    secure=True,
                    rest={"HttpOnly": None},
                )
        elif mode == "password":
            resp = self.http.post(
                "https://passport2.chaoxing.com/fanyalogin",
                data=login_fields(phone, password, AESCipher()),
            )
            if resp.json().get("status") is not True:
                raise CatalogError(
                    "登录失败，请检查账号密码或在学习通完成身份验证。", 401
                )
        else:
            raise CatalogError("请选择登录方式。", 400)
        cookies = self.http.cookies.get_dict()
        user = cookies.get("_uid") or cookies.get("UID")
        if not user:
            raise CatalogError("没有可用的登录状态，请使用手机号登录。", 401)
        self.refresh()
        self.owner = sha256(("chaoxing-webui/" + user).encode()).hexdigest()[:24]

    def refresh(self):
        courses = Chaoxing.get_course_list(session=self.http)
        self.courses = {f"{c['courseId']}-{c['clazzId']}": c for c in courses}
        self.chapters.clear()

    def listing(self):
        return [
            {
                "key": key,
                "title": c["title"],
                "teacher": c["teacher"],
                "description": c["desc"],
            }
            for key, c in self.courses.items()
        ]

    def select_courses(self, value):
        from api.exceptions import InputFormatError
        from main import filter_courses

        if not isinstance(value, str) or not value.strip():
            raise CatalogError("请输入课程 ID，或输入 all 选择全部课程。", 400)
        ids = value.replace("，", ",").split(",")
        try:
            courses = filter_courses(list(self.courses.values()), ids)
        except InputFormatError as exc:
            raise CatalogError(str(exc).split("可用课程如下")[0], 400) from exc
        return [f"{c['courseId']}-{c['clazzId']}" for c in courses]

    def active_checkins(self, key):
        items = pending_sign_activities(
            Chaoxing.get_activity_list(self.course(key), session=self.http)
        )
        return [item["name"] for item in items]

    def course(self, key):
        if key not in self.courses:
            raise CatalogError("课程不在当前账号的目录中，请刷新课程。", 404)
        return self.courses[key]

    def contents(self, key):
        c = self.course(key)
        points = Chaoxing.get_course_point(
            c["courseId"], c["clazzId"], c["cpi"], session=self.http
        )["points"]
        self.chapters[key] = {p["id"]: p for p in points}
        result = []
        for p in points:
            result.append(
                {
                    "id": p["id"],
                    "title": p["title"],
                    "visited": p["has_finished"],
                    "locked": p["need_unlock"],
                    "pendingCount": p.get("pendingCount"),
                    "url": chapter_url(c, p["id"]),
                }
            )
        return result

    def course_for_open_chapter(self, key, chapter):
        c = self.course(key)
        p = self.chapters.get(key, {}).get(chapter)
        if p is None or p["need_unlock"]:
            raise CatalogError("请在目录中选择已开放的章节。", 403)
        return c

    def cards(self, c, chapter, *, include_passed_work=False):
        params = {
            "clazzid": c["clazzId"],
            "courseid": c["courseId"],
            "knowledgeid": chapter,
            "ut": "s",
            "cpi": c["cpi"],
            "mooc2": 1,
            "v": "2025-0424-1038-3",
        }
        for index in range(7):
            page = self.http.get(
                PORTAL + "/mooc-ans/knowledge/cards", params={**params, "num": index}
            )
            jobs, info = decode_course_card(
                page.text, include_passed_work=include_passed_work
            )
            if info.get("notOpen"):
                raise CatalogError("学习通尚未开放此章节。", 403)
            yield jobs, info

    def media_completed(self, key, chapter):
        flags = [
            flag
            for _, info in self.cards(
                self.course(key), chapter, include_passed_work=True
            )
            for flag in info.get("mediaCompleted", [])
        ]
        return bool(flags) and all(flags)

    def chapter_confirmed(self, key, chapter, *, expect_quiz, submitted_work=()):
        point = next((p for p in self.contents(key) if p["id"] == chapter), None)
        if (
            not point
            or not point["visited"]
            or point["locked"]
            or point.get("pendingCount")
        ):
            return False
        found_quiz = False
        for jobs, _ in self.cards(self.course(key), chapter, include_passed_work=True):
            for job in jobs:
                if (
                    job["type"] != "workid"
                    or not job.get("jobid")
                    or not (
                        job.get("passed") is True
                        or (
                            job.get("passed") is None
                            and job["jobid"].removeprefix("work-") in submitted_work
                        )
                    )
                ):
                    return False
                found_quiz = True
        return found_quiz or not expect_quiz

    def work_page(self, c, chapter, job, info):
        job_id = str(job["jobid"])
        args = {
            "api": 1,
            "workId": job_id.removeprefix("work-"),
            "jobid": job_id,
            "originJobId": job_id,
            "needRedirect": "true",
            "skipHeader": "true",
            "knowledgeid": chapter,
            "ktoken": info.get("ktoken", ""),
            "cpi": c["cpi"],
            "ut": "s",
            "clazzId": c["clazzId"],
            "type": "",
            "enc": job["enc"],
            "mooc2": 1,
            "courseid": c["courseId"],
        }
        return self.http.get(PORTAL + "/mooc-ans/api/work", params=args)

    def review(self, key, chapter):
        c = self.course_for_open_chapter(key, chapter)
        questions = []
        fonts = {}
        tables = {}
        seen = set()
        unavailable = 0
        for jobs, info in self.cards(c, chapter, include_passed_work=True):
            for job in jobs:
                if job["type"] != "workid" or not job["jobid"] or job["jobid"] in seen:
                    continue
                job_id = str(job["jobid"])
                seen.add(job["jobid"])
                page = self.work_page(c, chapter, job, info)
                soup = BeautifulSoup(page.text, "lxml")
                style = soup.select_one("style#cxSecretStyle")
                protected = (
                    style is not None or soup.select_one(".font-cxsecret") is not None
                )
                font_id = None
                if protected:
                    font = display_font(style.get_text() if style is not None else "")
                    if not font:
                        unavailable += 1
                        continue
                    font_id, encoded, data = font
                    if font_id not in tables:
                        tables[font_id] = FontDecoder.reading_table(data)
                    items = visible_questions(soup, tables[font_id])
                    if any("readable" not in item for item in items):
                        fonts[font_id] = encoded
                else:
                    items = review_questions(page.text)
                if not items:
                    unavailable += 1
                for idx, item in enumerate(items):
                    questions.append(
                        {
                            "id": f"{job_id}-{item['id'] or idx}",
                            **({"font": font_id} if font_id else {}),
                            **({"readable": item["readable"]} if "readable" in item else {}),
                            **({"completedReview": True} if font_id and job.get("passed") is True else {}),
                            "type": item["type"],
                            "title": practice_text(item["title"]),
                            "options": [
                                practice_text(v) for v in item["options"].splitlines()
                            ],
                        }
                    )
        return {
            "questions": questions,
            "unavailable": unavailable,
            **({"fonts": fonts} if fonts else {}),
        }


def review_questions(html):
    soup = BeautifulSoup(html, "lxml")
    if soup.select_one("form .singleQuesId .TiMu"):
        return decode_questions_info(html)["questions"]
    return visible_questions(soup)


def display_font(css):
    match = re.search(
        r"""url\(\s*['"]?data:[^,()]{1,100};base64,([A-Za-z0-9+/=\s]+)['"]?\s*\)""",
        css,
        re.IGNORECASE,
    )
    if not match:
        return None
    encoded = "".join(match[1].split())
    if len(encoded) > 4_000_000:
        return None
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:
        return None
    if data[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"wOFF", b"wOF2"):
        return None
    return sha256(data).hexdigest(), encoded, data


def readable_field(element, table, marked):
    pieces = []
    for node in element.strings:
        value = node.strip()
        if not value:
            continue
        if not marked or node.find_parent(class_="font-cxsecret") is not None:
            chars = [
                table.get(ord(char), None if unicodedata.category(char) == "Co" else char)
                for char in value
            ]
            if None in chars:
                return None
            value = "".join(chars)
        pieces.append(value)
    return " ".join(pieces)


def visible_questions(soup, table=None):
    for image in soup.select(".singleQuesId img"):
        image.replace_with("〔图片见原题〕")
    questions = []
    marked = table and soup.select_one(".font-cxsecret") is not None
    for node in soup.select(".singleQuesId"):
        heading = node.select_one(".Zy_TItle, .newZy_TItle")
        if not heading:
            continue
        if heading.name == "span" and heading.parent is not None:
            heading = heading.parent
        kind = node.select_one(".TiMu")
        options = node.select("ul li")
        item = {
            "id": node.get("data", ""),
            "type": TYPES.get(kind.get("data"), "unknown") if kind else "unknown",
            "title": heading.get_text(" ", strip=True),
            "options": "\n".join(li.get_text(" ", strip=True) for li in options),
        }
        if table:
            title = readable_field(heading, table, marked)
            choices = [readable_field(li, table, marked) for li in options]
            if title is not None and None not in choices:
                item["readable"] = {
                    "title": title,
                    "options": "\n".join(choices).splitlines(),
                }
        questions.append(item)
    return questions


def practice_text(value):
    if "<img" in value.lower():
        soup = BeautifulSoup(value, "html.parser")
        for image in soup.find_all("img"):
            image.replace_with("〔图片见原题〕")
        return soup.get_text()
    return value
