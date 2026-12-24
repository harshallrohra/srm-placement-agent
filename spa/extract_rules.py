"""Rule-based extraction of placement notices.

Used on its own when no language model is available, and as a cross-check
on what the model returns (numbers the model 'finds' must appear in the text).
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional

from .models import Eligibility, JobType, Notice

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

MASS_RECRUITERS = {"tcs", "infosys", "wipro", "cognizant", "accenture", "capgemini",
                   "hcl", "tech mahindra", "ltimindtree"}

NON_TECH_WORDS = ("sales", "business development", "hr ", "human resources", "talent acquisition",
                  "trainer", "operations executive", "presales", "marketing", "customer success")

FIELD_PATTERNS = {
    "company": r"(?im)^\s*(?:company|organi[sz]ation)\s*[:\-]\s*(.+)$",
    "role": r"(?im)^\s*(?:role|position|designation|job title)\s*[:\-]\s*(.+)$",
    "location": r"(?im)^\s*(?:location|job location)\s*[:\-]\s*(.+)$",
}


def _first(pattern: str, text: str) -> Optional[str]:
    m = re.search(pattern, text)
    return m.group(1).strip() if m else None


def parse_lpa(text: str) -> Optional[float]:
    """'CTC: 6.5 LPA', 'CTC - Rs. 12,10,000', '₹9.1 - 9.6 LPA' -> lakhs per annum (lower bound)."""
    m = re.search(r"(?i)(?:ctc|package|salary)[^\n\d₹]*(?:rs\.?|inr|₹)?\s*([\d.]+)\s*(?:-|–|to)?\s*[\d.]*\s*(lpa|lakhs?|l\b)",
                  text)
    if m:
        return float(m.group(1))
    m = re.search(r"(?i)(?:ctc|package|salary)[^\n\d₹]*(?:rs\.?|inr|₹)\s*([\d,]{6,})", text)
    if m:
        return round(int(m.group(1).replace(",", "")) / 100000, 2)
    return None


def parse_stipend(text: str) -> Optional[int]:
    m = re.search(r"(?i)stipend[^\n\d₹]*(?:rs\.?|inr|₹)?\s*([\d,]+)\s*(k\b)?", text)
    if not m:
        return None
    value = int(m.group(1).replace(",", ""))
    return value * 1000 if m.group(2) else value


def _parse_date_str(s: str, default_year: int) -> Optional[date]:
    s = s.strip().lower().replace(",", " ")
    m = re.match(r"(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]+([a-z]{3,9}|\d{1,2})(?:[\s\-/.]+(\d{2,4}))?", s)
    if not m:
        return None
    day = int(m.group(1))
    mon_raw = m.group(2)
    month = int(mon_raw) if mon_raw.isdigit() else MONTHS.get(mon_raw[:3])
    year = int(m.group(3)) if m.group(3) else default_year
    if year < 100:
        year += 2000
    if not month:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_time(s: str) -> tuple[int, int]:
    m = re.search(r"(?i)(\d{1,2})(?::(\d{2}))?\s*(am|pm)", s)
    if not m:
        return 23, 59
    h, mins, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
    if ap == "pm" and h != 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    return h, mins


def parse_deadline(text: str, default_year: int) -> Optional[datetime]:
    m = re.search(r"(?im)(?:apply by|last date(?: to apply)?|deadline|register by)\s*[:\-]?\s*(.+)$", text)
    if not m:
        return None
    d = _parse_date_str(m.group(1), default_year)
    if not d:
        return None
    h, mins = _parse_time(m.group(1))
    return datetime(d.year, d.month, d.day, h, mins)


def parse_visit(text: str, default_year: int) -> Optional[date]:
    m = re.search(r"(?im)(?:date of visit|visit date|drive date|campus visit)\s*[:\-]?\s*(.+)$", text)
    return _parse_date_str(m.group(1), default_year) if m else None


def parse_eligibility(text: str) -> Eligibility:
    e = Eligibility()
    m = re.search(r"(?i)(?:cgpa|gpa)\s*(?:of)?\s*(?:>=|≥|above|min(?:imum)?\.?)?\s*[:\-]?\s*(\d{1,2}(?:\.\d+)?)", text)
    if m and float(m.group(1)) <= 10:
        e.min_cgpa = float(m.group(1))
    e.batches = sorted({int(y) for y in re.findall(r"(?i)(20[2-3]\d)\s*(?:batch|pass(?:ing)?\s*out|graduat)", text)}
                       | {int(y) for y in re.findall(r"(?i)batch\s*[:\-]?\s*(20[2-3]\d)", text)})
    both = re.search(r"(?i)10th\s*(?:and|&|,)\s*12th[^\n\d]{0,25}(\d{2}(?:\.\d+)?)\s*%", text)
    if both:
        e.min_10th_pct = e.min_12th_pct = float(both.group(1))
        return _branches(e, text)
    m = re.search(r"(?i)10th[^\n\d]{0,25}(\d{2}(?:\.\d+)?)\s*%", text)
    if m:
        e.min_10th_pct = float(m.group(1))
    m = re.search(r"(?i)(?:12th|hsc|diploma)[^\n\d]{0,25}(\d{2}(?:\.\d+)?)\s*%", text)
    if m:
        e.min_12th_pct = float(m.group(1))
    return _branches(e, text)


def _branches(e: Eligibility, text: str) -> Eligibility:
    if re.search(r"(?i)no (?:active |standing )?backlogs?", text):
        e.backlogs_allowed = False
    m = re.search(r"(?im)^\s*(?:branch(?:es)?|eligible branches|department)\s*[:\-]\s*(.+)$", text)
    if m:
        e.branches = [b.strip().upper() for b in re.split(r"[,/]| and ", m.group(1)) if b.strip()]
    return e


def parse_job_type(text: str) -> JobType:
    t = text.lower()
    if re.search(r"intern(ship)?\s*(\+|leads to|followed by|with ppo|→|->)\s*(full[\s-]?time|fte|ppo)", t) or "ppo" in t:
        return JobType.INTERN_TO_FULL_TIME
    if "intern" in t:
        return JobType.INTERN
    if "full time" in t or "full-time" in t or "fte" in t:
        return JobType.FULL_TIME
    return JobType.UNKNOWN


def extract_with_rules(notice_id: str, text: str, default_year: int = 2027) -> Notice:
    n = Notice(notice_id=notice_id, raw_text=text)
    for name, pat in FIELD_PATTERNS.items():
        setattr(n, name, _first(pat, text))
    n.ctc_lpa = parse_lpa(text)
    n.stipend_per_month = parse_stipend(text)
    n.job_type = parse_job_type(text)
    n.apply_by = parse_deadline(text, default_year)
    n.visit_date = parse_visit(text, default_year)
    n.eligibility = parse_eligibility(text)
    n.form_url = _first(r"(https?://(?:forms\.gle|docs\.google\.com/forms)\S+)", text)
    finish(n)
    return n


def finish(n: Notice) -> None:
    """Derived fields and the list of things the notice did not say."""
    if n.company:
        n.is_mass_recruiter = n.company.strip().lower() in MASS_RECRUITERS
    if n.role and n.is_tech is None:
        n.is_tech = not any(w in f" {n.role.lower()} " for w in NON_TECH_WORDS)
    n.missing_fields = [f for f in ("company", "role", "apply_by") if not getattr(n, f)]
    if n.ctc_lpa is None and n.stipend_per_month is None:
        n.missing_fields.append("pay")
