"""Model-based extraction through a local Ollama server (free, runs on the laptop).

The model is asked for strict JSON. Its answer is then checked against the
rule-based result: a number the model reports must actually appear in the
notice text, otherwise the rule-based value wins. This stops the model from
inventing a CTC or a cutoff.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Optional, Protocol

import requests

from .extract_rules import extract_with_rules, finish
from .models import NOTICE_KINDS, Eligibility, JobType, Notice

SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(NOTICE_KINDS)},
        "company": {"type": ["string", "null"]},
        "role": {"type": ["string", "null"]},
        "ctc_lpa": {"type": ["number", "null"]},
        "stipend_per_month": {"type": ["integer", "null"]},
        "job_type": {"type": "string", "enum": [j.value for j in JobType]},
        "apply_by": {"type": ["string", "null"], "description": "ISO 8601 date-time"},
        "visit_date": {"type": ["string", "null"], "description": "ISO 8601 date"},
        "location": {"type": ["string", "null"]},
        "is_tech": {"type": ["boolean", "null"]},
        "min_cgpa": {"type": ["number", "null"]},
        "batches": {"type": "array", "items": {"type": "integer"}},
        "branches": {"type": "array", "items": {"type": "string"}},
        "min_10th_pct": {"type": ["number", "null"]},
        "min_12th_pct": {"type": ["number", "null"]},
        "backlogs_allowed": {"type": ["boolean", "null"]},
    },
    "required": ["kind", "company", "role", "job_type"],
}

PROMPT = """You read Indian college placement notices and return JSON only.
kind is one of:
- new_opportunity: a new job, internship or recruitment drive students can apply to
- registration_step: a follow-up for students who already applied (register on the company link,
  fill a form, re-verify details, deadline extended for registration)
- competition: hackathon, case challenge, innovation contest, ambassador programme (even if it offers PPIs)
- event: pre-placement talk, webinar, training session, mock test, interview instructions, alumni session
- general: anything else (information, cancellations, counselling, portals)
Rules:
- Use null when the notice does not say something. Never guess.
- ctc_lpa is the full-time CTC in lakhs per annum (12,10,000 -> 12.1).
- stipend_per_month is in rupees (35K -> 35000).
- is_tech is false for sales, HR, trainer, operations or presales roles.
- Dates without a year belong to {year}.

Notice:
\"\"\"{text}\"\"\""""


class LLMClient(Protocol):
    def extract(self, text: str, year: int) -> dict: ...


class OllamaClient:
    def __init__(self, model: str = "llama3.2", host: str = "http://localhost:11434", timeout: int = 120):
        self.model, self.host, self.timeout = model, host.rstrip("/"), timeout

    def available(self) -> bool:
        try:
            return requests.get(f"{self.host}/api/tags", timeout=3).ok
        except requests.RequestException:
            return False

    def extract(self, text: str, year: int) -> dict:
        r = requests.post(f"{self.host}/api/chat", timeout=self.timeout, json={
            "model": self.model,
            "stream": False,
            "format": SCHEMA,
            "options": {"temperature": 0},
            "messages": [{"role": "user", "content": PROMPT.format(year=year, text=text[:6000])}],
        })
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])


def _num_in_text(value: Optional[float], text: str) -> bool:
    """True if the number appears in the text (as 6.5, 6,50,000 or 650000 style)."""
    if value is None:
        return True
    digits = re.sub(r"[^\d.]", " ", text.replace(",", ""))
    candidates = {float(x) for x in digits.split() if x.replace(".", "", 1).isdigit()}
    return any(abs(c - value) < 1e-6 or abs(c / 100000 - value) < 1e-6 or abs(c / 1000 - value) < 1e-6
               for c in candidates)


PAY_WORDS = {
    "stipend": r"stipend",
    "ctc": r"ctc|salary|package|lpa|per annum|compensation",
}


def _pay_near_word(value: Optional[float], text: str, which: str, window: int = 45) -> bool:
    """A pay figure from the model must sit next to a pay word ('Stipend: 40,000', 'CTC 12 LPA').
    Stops prize money ('cash prize of ₹2.25 lakhs, ₹40,000 per member') being read as pay."""
    if value is None:
        return True
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", text):
        try:
            n = float(m.group().replace(",", ""))
        except ValueError:
            continue
        if not any(abs(c - value) < 1e-6 for c in (n, n / 100000, n * 1000, n / 1000)):
            continue
        near = text[max(0, m.start() - window): m.end() + window]
        if re.search(rf"(?i){PAY_WORDS[which]}", near) and not re.search(r"(?i)prize|reward|worth|voucher", near):
            return True
    return False


def _checked_num(model_value, rules_value, text: str):
    """Rules value wins when the model says nothing or reports a number absent from the text."""
    if model_value is None or not _num_in_text(model_value, text):
        return rules_value
    return model_value


def _words_in_text(phrase: str, text: str) -> bool:
    """Every word of a company name must appear in the notice (stops invented names)."""
    words = re.findall(r"[a-z0-9]+", phrase.lower())
    low = text.lower()
    return bool(words) and all(w in low for w in words)


def _word_in_text(word: str, text: str) -> bool:
    return bool(word) and re.search(rf"(?i)\b{re.escape(word)}\b", text) is not None


def _date(s: Optional[str]) -> Optional[date]:
    try:
        return date.fromisoformat(s[:10]) if s else None
    except ValueError:
        return None


def _datetime(s: Optional[str]) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(s) if s else None
    except ValueError:
        d = _date(s)
        return datetime(d.year, d.month, d.day, 23, 59) if d else None


def extract(notice_id: str, text: str, client: Optional[LLMClient] = None, year: int = 2027,
            trust: str = "checked") -> Notice:
    """Best available extraction.

    trust="checked": the model's values must be backed by the notice text (rules win otherwise).
    trust="full":    the model's values are used as they come; rules only fill what it left empty.
    """
    rules = extract_with_rules(notice_id, text, year)
    if client is None:
        return rules
    try:
        m = client.extract(text, year)
    except Exception:            # model down or bad JSON: fall back, never crash the run
        return rules
    if trust == "full":
        return _trust_model(notice_id, text, m, rules)

    n = Notice(notice_id=notice_id, raw_text=text)
    n.posted, n.title, n.apply_url = rules.posted, rules.title, rules.apply_url
    n.kind = rules.kind
    if rules.posted and m.get("kind") in NOTICE_KINDS:     # portal post: the model is better at the type
        n.kind = m["kind"]
        # ...except that small models call any contest with PPIs a job: trust clear contest words when no pay is stated
        if rules.kind == "competition" and n.kind == "new_opportunity" and rules.stipend_per_month is None \
                and rules.ctc_lpa is None:
            n.kind = "competition"
    company = m.get("company")
    n.company = company if company and _words_in_text(company, text) else rules.company
    n.role = m.get("role") or rules.role
    n.location = m.get("location") or rules.location
    ctc, stipend = m.get("ctc_lpa"), m.get("stipend_per_month")
    n.ctc_lpa = _checked_num(ctc if _pay_near_word(ctc, text, "ctc") else None, rules.ctc_lpa, text)
    n.stipend_per_month = _checked_num(stipend if _pay_near_word(stipend, text, "stipend") else None,
                                       rules.stipend_per_month, text)
    try:
        n.job_type = JobType(m.get("job_type", "unknown"))
    except ValueError:
        n.job_type = rules.job_type
    if n.job_type == JobType.UNKNOWN:
        n.job_type = rules.job_type
    n.apply_by = rules.apply_by or _datetime(m.get("apply_by"))
    n.visit_date = rules.visit_date or _date(m.get("visit_date"))
    n.is_tech = m.get("is_tech")
    r = rules.eligibility
    n.eligibility = Eligibility(
        min_cgpa=_checked_num(m.get("min_cgpa"), r.min_cgpa, text),
        batches=r.batches or [y for y in (m.get("batches") or []) if str(y) in text],
        branches=r.branches or [b.upper() for b in (m.get("branches") or []) if _word_in_text(b, text)],
        min_10th_pct=_checked_num(m.get("min_10th_pct"), r.min_10th_pct, text),
        min_12th_pct=_checked_num(m.get("min_12th_pct"), r.min_12th_pct, text),
        backlogs_allowed=r.backlogs_allowed if r.backlogs_allowed is not None else m.get("backlogs_allowed"),
    )
    n.form_url = rules.form_url
    finish(n)
    return n


def _trust_model(notice_id: str, text: str, m: dict, rules: Notice) -> Notice:
    """Full-trust mode: take the model's answer as it stands."""
    n = Notice(notice_id=notice_id, raw_text=text)
    n.posted, n.title, n.apply_url, n.form_url = rules.posted, rules.title, rules.apply_url, rules.form_url
    n.kind = m.get("kind") if m.get("kind") in NOTICE_KINDS and rules.posted else rules.kind
    n.company = m.get("company") or rules.company
    n.role = m.get("role") or rules.role
    n.location = m.get("location") or rules.location
    n.ctc_lpa = m.get("ctc_lpa") if m.get("ctc_lpa") is not None else rules.ctc_lpa
    n.stipend_per_month = m.get("stipend_per_month") if m.get("stipend_per_month") is not None \
        else rules.stipend_per_month
    try:
        n.job_type = JobType(m.get("job_type", "unknown"))
    except ValueError:
        n.job_type = rules.job_type
    n.apply_by = _datetime(m.get("apply_by")) or rules.apply_by
    n.visit_date = _date(m.get("visit_date")) or rules.visit_date
    n.is_tech = m.get("is_tech")
    r = rules.eligibility
    pick = lambda key, fallback: m.get(key) if m.get(key) is not None else fallback
    n.eligibility = Eligibility(
        min_cgpa=pick("min_cgpa", r.min_cgpa), batches=m.get("batches") or r.batches,
        branches=[b.upper() for b in (m.get("branches") or [])] or r.branches,
        min_10th_pct=pick("min_10th_pct", r.min_10th_pct), min_12th_pct=pick("min_12th_pct", r.min_12th_pct),
        backlogs_allowed=pick("backlogs_allowed", r.backlogs_allowed))
    finish(n)
    return n

