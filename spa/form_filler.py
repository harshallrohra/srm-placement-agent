"""The agent fills and submits Google Forms for you.

It opens the form in a real browser, reads every question, works out each answer from your
profile (the language model does the matching, simple rules cover the obvious fields), fills
it in and presses Submit. Every step goes to a live feed the dashboard shows.

Forms that need a Google sign-in use a browser profile kept on your laptop (~/.spa/browser):
the first time, the browser opens and you sign in yourself. The agent never types passwords.
Links that are not Google Forms (Workday, Unstop, company sites) are opened for you instead.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional, Protocol

import requests

from .models import StudentProfile

Feed = Callable[[str], None]
CONFIRM = re.compile(r"(?i)your response has been recorded|response recorded|thanks for submitting")
CLOSED = re.compile(r"(?i)no longer accepting responses|form is closed|closedform")


@dataclass
class Question:
    index: int
    title: str
    kind: str                      # text | paragraph | radio | checkbox | dropdown | date | unknown
    options: list[str] = field(default_factory=list)
    required: bool = False


@dataclass
class FormResult:
    status: str                    # submitted | filled | needs_signin | closed | not_a_form | missing_answers | failed
    title: str = ""
    answers: dict = field(default_factory=dict)
    message: str = ""
    screenshot: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


# ---------- answering ----------

def _yes_option(options: list[str]) -> Optional[str]:
    return next((o for o in options if re.match(r"(?i)^\s*(yes|interested|i agree|agree|confirm)", o)), None)


def heuristic_answer(q: Question, p: StudentProfile) -> Optional[str]:
    """Answers that need no judgement: identity fields and plain willingness questions."""
    t = q.title.lower()
    college = p.college_email or p.email
    table = [
        (r"\b(register|reg\.?|registration|roll)\s*(no|number|num)?\b", p.register_no),
        (r"(college|official|srm|university|institute)\s*(mail|e-?mail)", college),
        (r"\be-?mail\b|\bmail id\b|\bgmail\b", p.email),
        (r"\b(phone|mobile|contact|whatsapp)\b", p.phone),
        (r"\bcgpa\b|\bgpa\b", f"{p.cgpa:g}"),
        (r"\b10th\b|\bsslc\b|\bx(th)?\s*%|\bclass 10\b", f"{p.pct_10th:g}"),
        (r"\b12th\b|\bhsc\b|\bxii\b|\bclass 12\b", f"{p.pct_12th:g}"),
        (r"\b(branch|department|dept|speciali[sz]ation|stream)\b", p.branch),
        (r"\b(batch|year of passing|passing year|graduation year|year of graduation)\b", str(p.batch)),
        (r"\bbacklogs?\b|\barrears?\b", str(p.active_backlogs)),
        (r"\b(full\s*)?name\b", p.name),
    ]
    if q.kind in ("radio", "dropdown", "checkbox"):
        if re.search(r"(?i)which (date|day|slot|time)|preferred (date|slot|time)", t) and q.options:
            return q.options[0]                     # the earliest slot offered
        if re.search(r"(?i)interested|willing|available|comfortable|agree|confirm|ready|accept|attend", t):
            return _yes_option(q.options)
        for pattern, value in table:            # e.g. a Branch dropdown: pick the option matching the profile
            if re.search(pattern, t) and value not in ("", None):
                return match_option(str(value), q.options)
        return None
    if re.search(r"(?i)if (you are )?not|if no\b|reason", t):
        return "NA"                                 # only asked of students who said no
    for pattern, value in table:
        if re.search(pattern, t) and value not in ("", None):
            return value
    return None


FORM_SCHEMA = {
    "type": "object",
    "properties": {"answers": {"type": "array", "items": {"type": "object", "properties": {
        "index": {"type": "integer"}, "answer": {"type": ["string", "null"]}}, "required": ["index", "answer"]}}},
    "required": ["answers"],
}

FORM_PROMPT = """You fill a college placement form for a student. Answer every question from the student's
profile. For choice questions, the answer must be exactly one of the options. Use null only when the profile
truly cannot answer it. Return JSON.

Student profile: {profile}
What the form is about: {about}
Questions: {questions}"""


class Answerer(Protocol):
    def answer(self, questions: list[Question], profile: StudentProfile, about: str) -> dict[int, Optional[str]]: ...


class OllamaAnswerer:
    def __init__(self, model: str = "llama3.2", host: str = "http://localhost:11434", timeout: int = 180):
        self.model, self.host, self.timeout = model, host.rstrip("/"), timeout

    def answer(self, questions, profile, about):
        prof = {k: v for k, v in asdict(profile).items() if k not in ("offers", "applied")}
        prompt = FORM_PROMPT.format(profile=json.dumps(prof), about=about[:1500],
                                    questions=json.dumps([asdict(q) for q in questions]))
        r = requests.post(f"{self.host}/api/chat", timeout=self.timeout, json={
            "model": self.model, "stream": False, "format": FORM_SCHEMA, "options": {"temperature": 0},
            "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        out = json.loads(r.json()["message"]["content"])
        return {int(a["index"]): a.get("answer") for a in out.get("answers", [])}


def match_option(answer: str, options: list[str]) -> Optional[str]:
    a = answer.strip().lower()
    for o in options:
        if o.strip().lower() == a:
            return o
    for o in options:
        if o.strip().lower().startswith(a) or a.startswith(o.strip().lower()):
            return o
    return None


def plan_answers(questions: list[Question], profile: StudentProfile, about: str,
                 answerer: Optional[Answerer]) -> dict[int, str]:
    """The model's answers (trusted as given); simple rules fill anything it left empty or got unusable."""
    ai: dict[int, Optional[str]] = {}
    if answerer is not None:
        try:
            ai = answerer.answer(questions, profile, about)
        except Exception:
            ai = {}
    final = {}
    for q in questions:
        value = ai.get(q.index)
        if value is not None and q.kind in ("radio", "dropdown"):
            value = match_option(str(value), q.options)
        if value in (None, ""):
            value = heuristic_answer(q, profile)
        if value not in (None, ""):
            final[q.index] = str(value)
    return final


# ---------- the browser part ----------

def read_form(page) -> tuple[str, list[Question]]:
    title = (page.title() or "").strip()
    questions = []
    items = page.locator('div[role="listitem"]')
    for i in range(items.count()):
        item = items.nth(i)
        heading = item.locator('[role="heading"]')
        if heading.count() == 0:
            continue
        raw = heading.first.inner_text().strip()
        required = "*" in raw or item.locator('[aria-required="true"]').count() > 0
        qtitle = re.sub(r"\s*\*\s*$", "", raw.split("\n")[0]).strip()
        if item.locator('[role="radio"]').count():
            kind, opts = "radio", [x for x in item.locator('[role="radio"]').evaluate_all(
                "els => els.map(e => e.getAttribute('data-value') || e.getAttribute('aria-label') || '')") if x]
        elif item.locator('[role="checkbox"]').count():
            kind, opts = "checkbox", [x for x in item.locator('[role="checkbox"]').evaluate_all(
                "els => els.map(e => e.getAttribute('data-answer-value') || e.getAttribute('aria-label') || '')") if x]
        elif item.locator('[role="listbox"]').count():
            kind, opts = "dropdown", [x for x in item.locator('[role="option"]').evaluate_all(
                "els => els.map(e => e.getAttribute('data-value') || '')") if x]
        elif item.locator("textarea").count():
            kind, opts = "paragraph", []
        elif item.locator('input[type="date"]').count():
            kind, opts = "date", []
        elif item.locator("input").count():
            kind, opts = "text", []
        else:
            continue
        questions.append(Question(i, qtitle, kind, opts, required))
    return title, questions


def fill_one(page, q: Question, value: str) -> None:
    item = page.locator('div[role="listitem"]').nth(q.index)
    if q.kind in ("text", "date"):
        item.locator("input").first.fill(value)
    elif q.kind == "paragraph":
        item.locator("textarea").first.fill(value)
    elif q.kind == "radio":
        item.locator(f'[role="radio"][data-value="{value}"]').first.click()
    elif q.kind == "checkbox":
        for v in [x.strip() for x in value.split(",") if x.strip()]:
            box = item.locator(f'[role="checkbox"][data-answer-value="{v}"]')
            if box.count():
                box.first.click()
    elif q.kind == "dropdown":
        item.locator('[role="listbox"]').first.click()
        page.locator(f'[role="option"][data-value="{value}"]').last.click()
        page.wait_for_timeout(300)


def _click_button(page, name: str) -> bool:
    btn = page.get_by_role("button", name=re.compile(rf"^\s*{name}\s*$", re.I))
    if btn.count() == 0:
        return False
    btn.first.click()
    page.wait_for_timeout(1200)
    return True


def run_form(url: str, profile: StudentProfile, about: str = "", answerer: Optional[Answerer] = None,
             submit: bool = True, headless: bool = True, user_data_dir: Optional[Path] = None,
             feed: Feed = print, screenshot_dir: Optional[Path] = None, any_host: bool = False) -> FormResult:
    """Open the form, answer it, fill it and (if submit) send it. Never raises; returns what happened."""
    from playwright.sync_api import sync_playwright

    feed(f"Opening the form: {url}")
    with sync_playwright() as pw:
        if user_data_dir:
            Path(user_data_dir).mkdir(parents=True, exist_ok=True)
            ctx = pw.chromium.launch_persistent_context(str(user_data_dir), headless=headless)
            browser = None
        else:
            browser = pw.chromium.launch(headless=headless)
            ctx = browser.new_context()
        page = ctx.new_page()
        result = FormResult("failed")
        try:
            page.goto(url, timeout=45000)
            page.wait_for_timeout(1500)
            if "accounts.google.com" in page.url:
                feed("This form needs you to sign in to Google first.")
                return _done(ctx, browser, FormResult("needs_signin", message="sign in to Google in the agent's browser"))
            if CLOSED.search(page.url) or CLOSED.search(page.content()):
                feed("The form is closed – it no longer accepts responses.")
                return _done(ctx, browser, FormResult("closed", title=page.title(), message="form is closed"))
            if not any_host and "docs.google.com/forms" not in page.url:
                feed("This is not a Google Form, so I opened it for you instead.")
                return _done(ctx, browser, FormResult("not_a_form", title=page.title(), message=page.url))

            all_answers: dict[str, str] = {}
            for page_no in range(1, 8):
                title, questions = read_form(page)
                result.title = title
                feed(f"Page {page_no}: found {len(questions)} question(s)" + (f" in '{title}'" if title else ""))
                answers = plan_answers(questions, profile, about or title, answerer)
                missing = [q.title for q in questions if q.required and q.index not in answers]
                for q in questions:
                    if q.index in answers:
                        fill_one(page, q, answers[q.index])
                        all_answers[q.title] = answers[q.index]
                        feed(f"  {q.title} → {answers[q.index]}")
                result.answers = all_answers
                shot = _shot(page, screenshot_dir)
                if missing:
                    feed("I could not answer: " + "; ".join(missing) + ". Not submitting.")
                    result.status, result.message, result.screenshot = "missing_answers", "; ".join(missing), shot
                    return _done(ctx, browser, result)
                if not submit:
                    feed("Filled everything (practice run, not submitted).")
                    result.status, result.screenshot = "filled", shot
                    return _done(ctx, browser, result)
                if _click_button(page, "Next"):
                    continue
                if not _click_button(page, "Submit"):
                    result.status, result.message, result.screenshot = "failed", "no Submit button found", shot
                    feed("I could not find the Submit button.")
                    return _done(ctx, browser, result)
                page.wait_for_timeout(1500)
                result.screenshot = _shot(page, screenshot_dir)
                if CONFIRM.search(page.content()):
                    feed("Submitted. The form says your response has been recorded.")
                    result.status = "submitted"
                else:
                    feed("Pressed Submit, but I could not see a confirmation. Please check the form.")
                    result.status, result.message = "failed", "no confirmation after submit"
                return _done(ctx, browser, result)
            result.message = "too many pages"
            return _done(ctx, browser, result)
        except Exception as exc:                        # a broken form must not crash the dashboard
            feed(f"Something went wrong: {exc}")
            result.status, result.message = "failed", str(exc)
            return _done(ctx, browser, result)


def _shot(page, folder: Optional[Path]) -> Optional[str]:
    if not folder:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"form_{len(list(folder.glob('form_*.png'))) + 1}.png"
    page.screenshot(path=str(path), full_page=True)
    return str(path)


def _done(ctx, browser, result: FormResult) -> FormResult:
    ctx.close()
    if browser:
        browser.close()
    return result
