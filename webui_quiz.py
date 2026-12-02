"""Fill visible chapter quiz controls in the student's course browser."""

import re
import time

from api.answer_check import check_judgement

QUESTIONS = ".singleQuesId:visible"
SUBMIT_ACTIONS = ("提交", "提交作业", "提交测验", "Submit")
SAVE_ACTIONS = ("暂存", "暂时保存", "保存", "保存答案", "Save")
SUBMISSION_RECEIPT = re.compile(
    r"^\s*(?:已提交|提交成功|作业已完成|测验已完成|待批阅|已批阅|本次成绩\s*[:：]?\s*\d+(?:\.\d+)?\s*分|Successfully submitted|Submitted successfully)[。.!！]?\s*$",
    re.I,
)
TYPES = {
    "0": "single",
    "1": "multiple",
    "2": "completion",
    "3": "judgement",
    "4": "shortanswer",
}


def normalize(text):
    return re.sub(r"\s+", "", text.strip()).casefold()


def choice_indexes(answer, options, kind, bank):
    if not answer:
        return []
    labels = [
        re.sub(r"^[A-Z](?:[.．、:：)）]\s*|\s+)", "", opt, flags=re.IGNORECASE)
        for opt in options
    ]
    if kind == "judgement":
        wanted = check_judgement(answer, bank.true_list, bank.false_list)
        return [
            i
            for i, s in enumerate(labels)
            if wanted != -1
            and check_judgement(s, bank.true_list, bank.false_list) == wanted
        ][:1]
    exact = [i for i, s in enumerate(labels) if normalize(s) == normalize(answer)]
    if exact:
        return exact if len(exact) == 1 else []
    if re.fullmatch(r"[A-Za-z](?:[ ,，、;；|#]*[A-Za-z])*", answer.strip()):
        indices = sorted({ord(s) - 65 for s in re.findall("[A-Z]", answer.upper())})
    else:
        parts = [normalize(s) for s in re.split(r"[#|;；\n]", answer)]
        indices = [i for i, s in enumerate(labels) if normalize(s) in parts]
        if len(indices) != len(set(parts)):
            return []
    if (
        not indices
        or max(indices) >= len(options)
        or (kind != "multiple" and len(indices) != 1)
    ):
        return []
    return indices


def question_data(node):
    kind_node = node.locator(".TiMu").first
    code = (
        kind_node.get_attribute("data")
        if kind_node.count()
        else node.get_attribute("data-type")
    )
    title = node.locator(".Zy_TItle,.newZy_TItle,legend").first
    options = node.locator("li:visible")
    labels = [
        (opt.get_attribute("aria-label") or opt.inner_text())
        .strip()
        .removesuffix("选择")
        .strip()
        for opt in options.all()
    ]
    return {
        "title": title.inner_text().strip() if title.count() else "",
        "type": TYPES.get(code, "unknown"),
        "options": "\n".join(labels),
    }, labels


def fill(node, info, options, answer, bank):
    if not answer:
        return False
    if info["type"] in ("single", "multiple", "judgement"):
        indices = choice_indexes(str(answer), options, info["type"], bank)
        if not indices:
            return False
        # Preserve choices already made by the user.
        if node.locator('input:checked,[aria-checked="true"]').count():
            return False
        entries = node.locator("li:visible")
        for idx in indices:
            opt = entries.nth(idx)
            control = opt.locator(
                "input:is([type=radio],[type=checkbox]):visible"
            ).first
            if control.count():
                control.check()
            else:
                label = opt.locator(
                    "label:visible,[role=radio]:visible,[role=checkbox]:visible"
                ).first
                (label if label.count() else opt).click()
                if not opt.evaluate("""el => el.matches('[aria-checked=true],.selected,.checked') ||
                    !!el.querySelector('input:checked,[aria-checked=true],.selected,.checked')"""):
                    return False
        return True
    fields = node.locator(
        "textarea:visible,input[type=text]:visible,[contenteditable=true]:visible"
    )
    values = re.split(r"[#|\n]", str(answer)) if fields.count() > 1 else [str(answer)]
    if (
        not fields.count()
        or fields.count() != len(values)
        or not all(v.strip() for v in values)
    ):
        return False
    for field in fields.all():
        if field.evaluate("e => (e.value ?? e.textContent ?? '').trim()"):
            return False
    for field, value in zip(fields.all(), values):
        field.fill(value.strip())
    return True


def action(frame, labels):
    pattern = re.compile("^(" + "|".join(labels) + ")$")
    for role in ("button", "link"):
        found = frame.get_by_role(role, name=pattern).first
        if found.count() and found.is_visible() and found.is_enabled():
            return found
    visible = frame.locator("a:visible,button:visible").filter(has_text=pattern).first
    return visible if visible.count() and visible.is_enabled() else None


def has_feedback(frame, pattern):
    found = frame.get_by_text(pattern).first
    return found.count() and found.is_visible()


def receipt_visible(frame, pattern=SUBMISSION_RECEIPT):
    return any(
        node.is_visible()
        and node.evaluate("e => !e.closest('.singleQuesId,button,a,[role=button]')")
        for node in frame.get_by_text(pattern).all()
    )


def perform_quiz(frame, task, bank, fields, previous=None):
    if not action(frame, SUBMIT_ACTIONS + SAVE_ACTIONS):
        if receipt_visible(frame):
            task.note("官网显示本次测验已提交")
            return "confirmed"
        task.attend("测验页没有可用的作答按钮，也未显示提交回执，请在官网核对。")
        return "manual"
    if not bank:
        task.needs_answer = True
        task.attend("本章测验需要手动作答。")
        return "manual"
    nodes = frame.locator(QUESTIONS).all()
    if frame.locator("#cxSecretStyle,.singleQuesId .font-cxsecret:visible").count():
        task.needs_answer = True
        task.attend(f"本章 {len(nodes)} 道题使用平台的保护字体，请在官方测验中作答。")
        return "manual"
    if frame.locator(
        ".singleQuesId"
    ).evaluate_all("""nodes => nodes.some(node =>
        node.querySelector('input:checked,[aria-checked=true],.selected,.checked') ||
        [...node.querySelectorAll('textarea,input[type=text],[contenteditable=true],input[type=hidden][name^=answer]')]
          .some(el => (el.type !== 'hidden' || /^answer[0-9]+$/.test(el.name)) && (el.value ?? el.textContent ?? '').trim()))"""):
        task.attend("官网已有作答草稿，请在官网核对或提交。")
        return "manual"
    parsed = [question_data(node) for node in nodes]
    inputs = [dict(q) for q, _ in parsed]
    task.note(f"正在为 {len(inputs)} 道章节题目查询题库")
    answers = []
    for index, question in enumerate(inputs):
        task.checkpoint()
        if index:
            task.delay(float(fields["delay"]))
        answer = task.lookup(lambda q=question: bank.query_all([q])[0])
        answers.append(answer)
        task.quiz = {"queried": index + 1, "total": len(inputs)}
    signature = tuple(str(value or "") for value in answers)
    if previous is not None:
        if signature in previous:
            task.attend("重做查询得到相同答案，需要核对原题。")
            return "manual"
        previous.add(signature)
    if not any(answers):
        task.attend(f"题库未匹配这 {len(nodes)} 道题，请在官方测验中作答。")
        return "manual"
    matched = 0
    for node, (info, labels), answer in zip(nodes, parsed, answers):
        task.checkpoint()
        if info["title"] and fill(node, info, labels, answer, bank):
            matched += 1
    if matched < len(nodes) and "TikuManual" in fields.get("provider", "").split(","):
        task.attend(f"题库已填写 {matched}/{len(nodes)} 题，其余题目需要手动作答。")
        return "manual"
    ratio = matched / len(nodes) if nodes else 0
    submit = (
        fields["submit"] == "true"
        and matched > 0
        and ratio >= float(fields["cover_rate"])
    )
    verb = "提交" if submit else "保存"
    button = action(frame, SUBMIT_ACTIONS if submit else SAVE_ACTIONS)
    task.note(f"题库已填写 {matched}/{len(nodes)} 题")
    if not button or not matched:
        task.attend("当前题目需要在官方章节核对。")
        return "manual"
    task.checkpoint()
    expected = (
        SUBMISSION_RECEIPT
        if submit
        else re.compile(
            r"^\s*(?:暂存成功|保存成功|已保存|已暂存|Saved successfully)[。.!！]?\s*$",
            re.I,
        )
    )

    if receipt_visible(frame, expected):
        task.attend("操作前页面已有结果提示，请核对本章提交状态。")
        return "manual"

    def handle_dialog(dialog):
        if (
            submit
            and dialog.type == "confirm"
            and re.search(r"提交|submit", dialog.message, re.IGNORECASE)
        ):
            dialog.accept()
        else:
            dialog.dismiss()

    page = frame.page
    page.on("dialog", handle_dialog)
    try:
        button.click()
        confirmed = False
        end = time.monotonic() + 4
        while time.monotonic() < end and not frame.is_detached():
            task.checkpoint()
            if receipt_visible(frame, expected):
                task.note("课程页面显示已" + verb)
                return "submitted" if submit else "saved"
            dialog = frame.get_by_role("dialog").filter(
                has_text=re.compile("提交|submit", re.IGNORECASE)
            )
            if submit and not confirmed and dialog.count() == 1:
                confirm = action(
                    dialog, ["确认提交", "确定提交", "确定", "Submit", "Confirm", "OK"]
                )
                if confirm:
                    confirm.click()
                    confirmed = True
            task.delay(0.2)
    finally:
        page.remove_listener("dialog", handle_dialog)
    task.attend("页面尚未显示" + verb + "成功，需要在官方章节核对。")
    return "manual"
