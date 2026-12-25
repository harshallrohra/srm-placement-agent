"""Rule-based extraction of placement notices.

Used on its own when no language model is available, and as a cross-check
on what the model returns (numbers the model 'finds' must appear in the text).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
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
    """'CTC: 6.5 LPA', 'CTC - Rs. 12,10,000', '₹9.1 - 9.6 LPA' -> lakhs per annum (lower bound).
    A monthly salary ('Salary : Rs.60000 to ... Per Month') is converted to a yearly figure."""
    m = re.search(r"(?i)salary[^\n\d₹]*(?:rs\.?|inr|₹)?\s*([\d,]{4,})[^\n]*per\s*month", text)
    if m:
        return round(int(m.group(1).replace(",", "")) * 12 / 100000, 2)
    m = re.search(r"(?i)(?:ctc|package|salary)[^\n\d₹]*(?:rs\.?|inr|₹)?\s*([\d.]+)\s*(?:-|–|to)?\s*[\d.]*\s*(lpa|lakhs?|l\b)",
                  text)
    if m:
        return float(m.group(1))
    m = re.search(r"(?i)(?:ctc|package|salary)[^\n\d₹]*(?:rs\.?|inr|₹)\s*([\d,]{6,})", text)
    if m:
        return round(int(m.group(1).replace(",", "")) / 100000, 2)
    return None


def parse_stipend(text: str) -> Optional[int]:
    """'Stipend: INR 75,000 per month', 'Stipend : 30,000', '₹40,000 per month stipend', '35K'."""
    m = re.search(r"(?i)stipend[^\n\d₹]{0,30}(?:rs\.?|inr|₹)?\s*([\d,]{2,})\s*(k\b)?", text)
    if not m:
        m = re.search(r"(?i)(?:rs\.?|inr|₹)\s*([\d,]{4,})\s*(k\b)?\s*(?:/|per)\s*month\s*stipend", text)
    if not m:
        return None
    value = int(m.group(1).replace(",", ""))
    if m.group(2):
        value *= 1000
    return value if value >= 1000 else None


def _parse_date_str(s: str, default_year: int, posted: Optional[date] = None) -> Optional[date]:
    s = s.strip().lower().replace(",", " ")
    if posted and re.match(r"^\W*(?:\d{1,2}(?::\d{2})?\s*(?:am|pm)\s+)?(today|eod|tonight)\b", s):
        return posted
    if posted and re.match(r"^\W*tomorrow\b", s):
        return posted + timedelta(days=1)
    # 'oct 30th 2026', 'september 13 2026'
    m = re.match(r"([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:\s+(\d{4}))?", s)
    if m and m.group(1)[:3] in MONTHS:
        try:
            return date(int(m.group(3) or default_year), MONTHS[m.group(1)[:3]], int(m.group(2)))
        except ValueError:
            return None
    # skip a leading time: '06:00 pm - 10.12.2026', '11:59 p.m. 20-08-2026', '02:00 pm  05 november 2026'
    s = re.sub(r"^\d{1,2}(?::\d{2}\s*(?:a\.?m\.?|p\.?m\.?)?|\s*(?:a\.?m\.?|p\.?m\.?))\s*[-–]?\s*(?=\d)", "", s)
    m = re.match(r"(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]+([a-z]{3,9}|\d{1,2})(?:[\s\-/.]+(\d{2,4}))?", s)
    if not m:
        m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]+([a-z]{3,9}|\d{1,2})[\s\-/.]+(\d{4})", s[:40])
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
    s = re.sub(r"(?i)([ap])\.m\.?", r"\1m", s)
    m = re.search(r"(?i)(\d{1,2})(?::(\d{2}))?\s*(am|pm)", s)
    if not m:
        return 23, 59
    h, mins, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
    if ap == "pm" and h != 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= mins <= 59):     # '6 30 pm' and other odd spellings
        return 23, 59
    return h, mins


DEADLINE_WORDS = (
    r"deadline for submission|apply by|last date(?: to (?:apply|register))?|deadline(?: to (?:register|apply|fill the form))?"
    r"|register by|registration (?:deadline|end date|closes?)|registrations? close[sd]?(?: on)?"
    r"|registrations continue until|application deadline|(?:google )?form closes|link closes on|open until"
    r"|on or before|extended (?:till|until)|(?:will |might |may )?closes? by|(?:closed|close) (?:today )?at"
    r"|before(?=\s+(?:eod|today|tonight|tomorrow|\d))")


def parse_deadline(text: str, default_year: int, posted: Optional[date] = None) -> Optional[datetime]:
    """First phrase like 'Deadline: 06:00 PM - 10.12.2026' or 'Last Date to Apply: 28th December 2026'.
    'Today 2 PM' is resolved against the date the notice was posted."""
    # lookahead so that 'The deadline has been extended until 30th August' still reaches 'extended until'
    for m in re.finditer(rf"(?i)(?=\b(?:{DEADLINE_WORDS})\b\s*(?:[:\-–]|is|on|by)?\s*([^\n]+))", text):
        tail = m.group(1)
        d = _parse_date_str(tail, default_year, posted)
        if d:
            h, mins = _parse_time(tail)
            return datetime(d.year, d.month, d.day, h, mins)
    # 'Application Window: 19 November – 30 November 2026' / 'Registrations: 7 – 20 September 2026'
    m = re.search(r"(?i)(?:application window|registrations?)\s*:\s*[^\n]*?[-–]\s*(\d{1,2}(?:st|nd|rd|th)?\s+[a-z]+\s+\d{4})", text)
    if m:
        d = _parse_date_str(m.group(1), default_year)
        if d:
            return datetime(d.year, d.month, d.day, 23, 59)
    return None


def parse_visit(text: str, default_year: int) -> Optional[date]:
    m = re.search(r"(?im)(?:date of visit|visit date|drive date|campus visit)\s*[:\-]?\s*(.+)$", text)
    return _parse_date_str(m.group(1), default_year) if m else None


def parse_eligibility(text: str) -> Eligibility:
    e = Eligibility()
    m = re.search(r"(?i)(?:cgpa|gpa)\s*(?:of)?\s*(?:>=|≥|above|min(?:imum)?\.?)?\s*[:\-]?\s*(\d{1,2}(?:\.\d+)?)", text)
    if m and float(m.group(1)) <= 10:
        e.min_cgpa = float(m.group(1))
    years = set()
    for m in re.finditer(r"(?i)((?:20[2-3]\d\s*(?:&|and|/|,)\s*)*20[2-3]\d)\s*(?:batch|pass(?:ing)?[\s-]*outs?|graduat)", text):
        years |= {int(y) for y in re.findall(r"20[2-3]\d", m.group(1))}
    for pat in (r"(?i)batch\s*(?:of)?\s*[:\-]?\s*(20[2-3]\d)", r"(?i)graduating in\s*(20[2-3]\d)",
                r"(?i)hiring\s*(20[2-3]\d)\s*graduates"):
        years |= {int(y) for y in re.findall(pat, text)}
    e.batches = sorted(years)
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


def parse_posted(text: str) -> Optional[date]:
    m = re.search(r"(?im)^\s*posted\s*:\s*(\d{1,2})/(\d{1,2})/(\d{4})", text)
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def title_of(text: str) -> str:
    return next((l.strip() for l in text.splitlines() if l.strip()), "")


TITLE_NOISE = re.compile(
    r"(?i)^(?:important notice|reminder|urgent|opportunity|internship opportunity|paid internship opportunity"
    r"|registration open|full-term internship opportunity|upcoming webinar)\b\s*[-–:|]*\s*")
SPLIT = re.compile(r"\s+[|–-]\s+|\s*\|\s*|\s+[-–]\s*|\s*[-–]\s+|\s+(?:is hiring|hiring|has|registrations?|recruitment|mandatory|company registration|role|willingness|mock test|pre[- ]placement)\b", re.I)
NOT_A_COMPANY = re.compile(r"(?i)^(?:notice to students|dear students|internship|placement|all eligible|upcoming)\b")


def company_from_title(title: str, body: str) -> Optional[str]:
    """SRM titles usually start with the company: 'RELIANCE INDUSTRIES - COMPANY REGISTRATION RQD'."""
    m = re.search(r"(?im)^\s*(?:company|organi[sz]ation|organiser)\s*[:\-]\s*(.+)$", body)
    if m:
        return m.group(1).strip()
    t = TITLE_NOISE.sub("", title.replace("🚀", "").replace("📢", "")).strip(" -–|:")
    t = TITLE_NOISE.sub("", t).strip(" -–|:")
    m = re.search(r"(?i)\bwith\s+([A-Z][\w&.' ]+?)\s*(?:[|–-]|$)", t) or re.search(r"(?i)\bat\s+([A-Z][\w&.' ]+)$", t)
    if m:
        return m.group(1).strip()
    head = SPLIT.split(t, maxsplit=1)[0].strip(" -–|:.'")
    head = re.sub(r"(?i)['’]s$", "", head)
    head = re.sub(r"(?i)\s+(?:ltd\.?|limited|technologies|technlogies|pvt\.?)\s*$", "", head).strip()
    if not head or NOT_A_COMPANY.search(head) or len(head.split()) > 5:
        return None
    return head


EVENT = re.compile(r"(?i)pre[- ]placement talk|\bppt\b|webinar|mock test|roadshow|internship fair|interview instructions"
                   r"|expert talk|leadership talk")
REG_STEP = re.compile(r"(?i)you have applied|students? (?:who have )?applied for|all students applied|applied for and are eligible"
                      r"|shortlisted students are required|have not yet (?:completed|registered)|role preference"
                      r"|registration (?:rqd|reqd|link \( ?mandatory)|time extended"
                      r"|mandatory company registration|registration link will be closed")
COMPETITION = re.compile(r"(?i)hackathon|competition|case challenge|innovation (?:program|challenge|marathon)"
                         r"|\bchallenge\b|campus ambassador|codevita|hackquest|techgium|teliport|prize")
OPPORTUNITY = re.compile(r"(?i)hiring|recruitment|internship|vacanc|willingness|apply|opening|opportunity")
GENERAL = re.compile(r"(?i)cancelled|no longer eligible|dashboard|tentative list|is now available")


def classify(title: str, body: str, has_pay: bool) -> str:
    text = f"{title}\n{body}"
    if GENERAL.search(text) and not REG_STEP.search(text):
        return "general"
    if REG_STEP.search(text):
        return "registration_step"
    if EVENT.search(title) or (EVENT.search(body) and not OPPORTUNITY.search(title)):
        return "event"
    if COMPETITION.search(text) and not (has_pay and re.search(r"(?i)stipend", text)):
        return "competition"
    if OPPORTUNITY.search(text) or has_pay:
        return "new_opportunity"
    return "general"


def extract_with_rules(notice_id: str, text: str, default_year: int = 2027) -> Notice:
    n = Notice(notice_id=notice_id, raw_text=text)
    for name, pat in FIELD_PATTERNS.items():
        setattr(n, name, _first(pat, text))
    n.posted = parse_posted(text)
    n.title = title_of(text)
    body = text.split("\n", 1)[1] if "\n" in text else text
    if not n.company:
        n.company = company_from_title(n.title, body)
    n.ctc_lpa = parse_lpa(text)
    n.stipend_per_month = parse_stipend(text)
    n.job_type = parse_job_type(text)
    n.apply_by = parse_deadline(text, n.posted.year if n.posted else default_year, n.posted)
    n.visit_date = parse_visit(text, default_year)
    n.eligibility = parse_eligibility(text)
    n.form_url = _first(r"(https?://(?:forms\.gle|docs\.google\.com/forms)\S+)", text)
    n.apply_url = _first(r"(https?://\S+)", text)
    if n.posted:   # a real portal post: classify it; hand-written samples stay job notices
        n.kind = classify(n.title, body, n.ctc_lpa is not None or n.stipend_per_month is not None)
    finish(n)
    return n


def finish(n: Notice) -> None:
    """Derived fields and the list of things the notice did not say."""
    if n.company:
        n.is_mass_recruiter = n.company.strip().lower() in MASS_RECRUITERS
    if n.role and n.is_tech is None:
        n.is_tech = not any(w in f" {n.role.lower()} " for w in NON_TECH_WORDS)
    if n.kind != "new_opportunity":
        n.missing_fields = []        # only job notices need company, role, deadline and pay
        return
    n.missing_fields = [f for f in ("company", "role", "apply_by") if not getattr(n, f)]
    if n.ctc_lpa is None and n.stipend_per_month is None:
        n.missing_fields.append("pay")
