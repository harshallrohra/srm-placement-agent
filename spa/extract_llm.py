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
from .models import Eligibility, JobType, Notice

SCHEMA = {
    "type": "object",
    "properties": {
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
    "required": ["company", "role", "job_type"],
}

PROMPT = """You read Indian college placement notices and return JSON only.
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


def extract(notice_id: str, text: str, client: Optional[LLMClient] = None, year: int = 2027) -> Notice:
    """Best available extraction: model + rule cross-check, or rules alone."""
    rules = extract_with_rules(notice_id, text, year)
    if client is None:
        return rules
    try:
        m = client.extract(text, year)
    except Exception:            # model down or bad JSON: fall back, never crash the run
        return rules

    n = Notice(notice_id=notice_id, raw_text=text)
    n.company = m.get("company") or rules.company
    n.role = m.get("role") or rules.role
    n.location = m.get("location") or rules.location
    n.ctc_lpa = m.get("ctc_lpa") if _num_in_text(m.get("ctc_lpa"), text) else rules.ctc_lpa
    n.stipend_per_month = (m.get("stipend_per_month")
                           if _num_in_text(m.get("stipend_per_month"), text) else rules.stipend_per_month)
    try:
        n.job_type = JobType(m.get("job_type", "unknown"))
    except ValueError:
        n.job_type = rules.job_type
    if n.job_type == JobType.UNKNOWN:
        n.job_type = rules.job_type
    n.apply_by = rules.apply_by or _datetime(m.get("apply_by"))
    n.visit_date = rules.visit_date or _date(m.get("visit_date"))
    n.is_tech = m.get("is_tech")
    e = Eligibility(
        min_cgpa=m.get("min_cgpa") if _num_in_text(m.get("min_cgpa"), text) else rules.eligibility.min_cgpa,
        batches=m.get("batches") or rules.eligibility.batches,
        branches=[b.upper() for b in (m.get("branches") or rules.eligibility.branches)],
        min_10th_pct=m.get("min_10th_pct") if _num_in_text(m.get("min_10th_pct"), text) else rules.eligibility.min_10th_pct,
        min_12th_pct=m.get("min_12th_pct") if _num_in_text(m.get("min_12th_pct"), text) else rules.eligibility.min_12th_pct,
        backlogs_allowed=m.get("backlogs_allowed") if m.get("backlogs_allowed") is not None else rules.eligibility.backlogs_allowed,
    )
    n.eligibility = e
    n.form_url = rules.form_url
    finish(n)
    return n
