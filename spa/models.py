"""Core data types shared by every part of the agent."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from enum import Enum
from typing import Optional


NOTICE_KINDS = (
    "new_opportunity",     # a drive / job / internship to apply for
    "registration_step",   # next step for a drive you already applied to (company link, form)
    "competition",         # hackathon, case challenge, ambassador programme
    "event",               # pre-placement talk, webinar, mock test, interview instructions
    "general",             # information only
)


class JobType(str, Enum):
    FULL_TIME = "full_time"
    INTERN = "intern"
    INTERN_TO_FULL_TIME = "intern_to_full_time"
    UNKNOWN = "unknown"


@dataclass
class Eligibility:
    """Criteria printed in a placement notice. None means 'not mentioned'."""
    min_cgpa: Optional[float] = None
    batches: list[int] = field(default_factory=list)
    branches: list[str] = field(default_factory=list)      # e.g. ["CSE", "IT"]; empty = all
    min_10th_pct: Optional[float] = None
    min_12th_pct: Optional[float] = None
    backlogs_allowed: Optional[bool] = None


@dataclass
class Notice:
    """One job notice, as extracted from a placement mail or portal post."""
    notice_id: str
    company: Optional[str] = None
    role: Optional[str] = None
    ctc_lpa: Optional[float] = None          # full-time CTC in lakhs per annum
    stipend_per_month: Optional[int] = None  # rupees
    job_type: JobType = JobType.UNKNOWN
    apply_by: Optional[datetime] = None
    visit_date: Optional[date] = None
    location: Optional[str] = None
    is_tech: Optional[bool] = None
    is_mass_recruiter: bool = False
    eligibility: Eligibility = field(default_factory=Eligibility)
    form_url: Optional[str] = None
    apply_url: Optional[str] = None          # first link in the notice
    kind: str = "new_opportunity"            # see NOTICE_KINDS
    posted: Optional[date] = None
    title: Optional[str] = None
    raw_text: str = ""
    missing_fields: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["job_type"] = self.job_type.value
        d["apply_by"] = self.apply_by.isoformat() if self.apply_by else None
        d["visit_date"] = self.visit_date.isoformat() if self.visit_date else None
        d["posted"] = self.posted.isoformat() if self.posted else None
        d.pop("raw_text", None)
        return d


@dataclass
class Offer:
    company: str
    ctc_lpa: float
    is_mass_recruiter: bool = False
    is_tech: bool = True


@dataclass
class StudentProfile:
    name: str
    register_no: str
    email: str
    batch: int
    branch: str
    cgpa: float
    pct_10th: float
    pct_12th: float
    active_backlogs: int = 0
    offers: list[Offer] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    phone: str = ""
    college_email: str = ""
    applied: list[str] = field(default_factory=list)   # companies whose drives you are in


class Verdict(str, Enum):
    APPLY = "apply"
    SKIP = "skip"
    ASK_STUDENT = "ask_student"


@dataclass
class Action:
    """A step the agent wants to take. Risky ones wait for the student's approval."""
    kind: str                     # calendar_event | reminder | tailor_resume | fill_form | notify
    summary: str
    requires_approval: bool = False
    payload: dict = field(default_factory=dict)
    status: str = "planned"       # planned | done | waiting_approval | skipped | failed


@dataclass
class Decision:
    notice: Notice
    verdict: Verdict
    reasons: list[str]
    warnings: list[str]
    actions: list[Action]
    recommendation: str = ""          # the agent's one-line advice: "Fill it: ..." / "Skip it: ..."
    decided_by: str = "rules"         # "ai" or "rules"
    confidence: Optional[float] = None
