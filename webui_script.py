"""Process chapter work over the connected account's HTTP session."""

import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from api.decode import decode_questions_info
from webui_catalog import PORTAL, CatalogError
from webui_quiz import SAVE_ACTIONS, SUBMISSION_RECEIPT, SUBMIT_ACTIONS, choice_indexes


def quiz_answer(question, answer, bank):
    if not answer:
        return None
    kind = question["type"]
    if kind in ("single", "multiple"):
        options = question["options"].splitlines()
        indexes = choice_indexes(str(answer), options, kind, bank)
        letters = [
            re.match(r"^([A-Z])(?:[.．、:：)）]|\s)", options[i].strip())
            for i in indexes
        ]
        if letters and all(letters):
            return "".join(m.group(1) for m in letters)
    elif kind == "judgement":
        indexes = choice_indexes(str(answer), ["正确", "错误"], kind, bank)
        if indexes:
            return ("true", "false")[indexes[0]]
    elif kind in ("completion", "shortanswer") and isinstance(answer, str):
        return answer.strip() or None
    return None


def process_quiz(task, client, page, bank, fields):
    """Return saved/submitted only after Chaoxing acknowledges the form."""
    if (urlsplit(page.url).scheme, urlsplit(page.url).netloc) != (
        "https",
        urlsplit(PORTAL).netloc,
    ):
        return "manual"
    soup = BeautifulSoup(page.text, "lxml")
    buttons = {
        el.get_text(strip=True) or el.get("value")
        for el in soup.select(
            "button:not([disabled]),a,input[type=submit]:not([disabled]),input[type=button]:not([disabled])"
        )
    }
    if not buttons.intersection(SUBMIT_ACTIONS + SAVE_ACTIONS):
        # Only accept receipt text in a server-rendered status or grade element.
        for node in soup.select(
            "output,[role=status],.workStatus,.work-status,.grade,.score,.totalScore"
        ):
            if node.find_parent(class_="singleQuesId") or any(
                el.has_attr("hidden")
                or el.get("aria-hidden") == "true"
                or re.search(
                    r"display\s*:\s*none|visibility\s*:\s*hidden",
                    el.get("style", ""),
                    re.I,
                )
                for el in (node, *node.parents)
            ):
                continue
            if SUBMISSION_RECEIPT.fullmatch(node.get_text(strip=True)):
                task.note("官网显示本次测验已提交")
                return "confirmed"
        return "manual"
    if not bank:
        task.needs_answer = True
        return "manual"
    form = soup.select_one("form .singleQuesId .TiMu")
    if not form:
        return "manual"
    form = form.find_parent("form")
    if not form.select_one('input[name="workAnswerId"],input[name="workId"]'):
        return "manual"
    target = PORTAL + "/mooc-ans/work/addStudentWorkNew"
    action = form.get("action")
    if action and urljoin(page.url, action) != target:
        return "manual"
    # Leave an existing draft, a read-only result or a verification prompt with its owner.
    if (
        form.select_one(
            'input:checked,textarea:not(:empty),[contenteditable="true"]:not(:empty),fieldset[disabled]'
        )
        or any(
            el.get("value")
            for el in form.select('input[name^="answer"]')
            if el.get("name", "")[6:].isdigit()
        )
        or any(
            s in soup.get_text(" ", strip=True)
            for s in ("请输入验证码", "请完成身份验证", "请完成人脸识别")
        )
    ):
        return "manual"
    if soup.select_one("#cxSecretStyle,.singleQuesId .font-cxsecret"):
        task.needs_answer = True
        return "manual"
    if any(
        not node.select_one(".TiMu .Zy_TItle") for node in form.select(".singleQuesId")
    ):
        return "manual"
    form_data = decode_questions_info(str(form))
    questions = form_data.pop("questions")
    if (
        not questions
        or any(not q["id"].isdigit() for q in questions)
        or len({q["id"] for q in questions}) != len(questions)
    ):
        return "manual"
    task.note(f"正在为 {len(questions)} 道章节题目查询题库")
    matched = 0
    for i, q in enumerate(questions):
        task.checkpoint()
        if i:
            task.delay(float(fields["delay"]))
        answers = task.lookup(lambda q=q: bank.query_all([dict(q)]))
        answer = quiz_answer(q, answers[0] if answers else None, bank)
        task.quiz = {"queried": i + 1, "total": len(questions)}
        form_data.update(q["answerField"])
        if answer is not None:
            form_data["answer" + q["id"]] = answer
            matched += 1
    if not matched or (
        matched < len(questions) and "TikuManual" in fields["provider"].split(",")
    ):
        return "manual"
    submit = fields["submit"] == "true" and matched / len(questions) >= float(
        fields["cover_rate"]
    )
    labels = SUBMIT_ACTIONS if submit else SAVE_ACTIONS
    if not buttons.intersection(labels):
        return "manual"
    form_data["pyFlag"] = "" if submit else "1"
    task.checkpoint()
    response = client.http.post(target, data=form_data, allow_redirects=False)
    try:
        accepted = response.status_code == 200 and response.json().get("status") is True
    except (ValueError, AttributeError):
        accepted = False
    if not accepted:
        raise CatalogError("学习通未确认测验结果，请在原章节核对。")
    task.note(
        f"学习通已确认{'提交' if submit else '暂存'}测验，题库匹配 {matched}/{len(questions)} 题"
    )
    return "submitted" if submit else "saved"


def study_in_script(client, key, chapter, task, bank, config):
    quiz_only = chapter["visited"]
    if quiz_only and config["study"]["quiz"] != "true":
        task.note("学习通目录已标记本章完成")
        return
    course = client.course(key)
    seen = set()
    manual = set()
    handled = False
    disabled = False
    cards = client.cards(course, chapter["id"])
    if task.strict and not quiz_only:
        cards = list(cards)
        if any(job["type"] in ("video", "audio") for jobs, _ in cards for job in jobs):
            task.attend("本章仍有音视频待播放，请在官方章节完成播放。")
    for jobs, info in cards:
        task.checkpoint()
        for job in jobs:
            kind = job["type"]
            if quiz_only and kind != "workid":
                continue
            if kind == "workid" and config["study"]["quiz"] == "true":
                if not job["jobid"] or job["jobid"] in seen:
                    continue
                task.expect_quiz = True
                seen.add(job["jobid"])
                page = client.work_page(course, chapter["id"], job, info)
                result = process_quiz(task, client, page, bank, config["tiku"])
                task.submitted = result in ("submitted", "confirmed")
                if result == "saved" and config["tiku"]["submit"] == "true":
                    manual.add("已暂存，覆盖率未达到自动提交门槛的测验")
                elif result == "manual":
                    manual.add("章节测验")
                else:
                    handled = True
            elif kind != "workid" and (
                kind not in ("video", "audio") or config["study"]["media"] == "true"
            ):
                manual.add(
                    {
                        "video": "音视频",
                        "audio": "音视频",
                        "document": "课件",
                        "read": "阅读",
                        "live": "直播",
                    }.get(kind, "课程内容")
                )
            else:
                disabled = True
    if not manual and (handled or quiz_only):
        return
    if not manual and disabled:
        return False
    reason = "、".join(sorted(manual)) or "本章内容"
    task.attend(f"{reason}需要在官方章节处理。")
