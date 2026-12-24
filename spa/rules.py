"""Eligibility checks and the college placement policy.

The policy is data (policy.yaml), not code, so another college can plug in
its own rules. The defaults follow SRM IST's published placement rules.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from .models import Notice, StudentProfile

DEFAULT_POLICY = {
    "two_x_rule": {
        "enabled": True,
        "applies_from_lpa": 5.0,      # offers below this do not restrict you
        "multiplier": 2.0,            # after an offer of X, only drives paying >= 2X
    },
    "mass_recruiter_exception": {
        "enabled": True,
        "below_lpa": 10.0,            # a mass-recruiter offer under 10 LPA does not trigger the 2X rule
        "still_eligible_above_lpa": 10.0,
    },
    "warn_non_tech": True,
}


def load_policy(path: Optional[Path]) -> dict:
    if path and path.exists():
        data = yaml.safe_load(path.read_text()) or {}
        merged = {**DEFAULT_POLICY, **data}
        return merged
    return DEFAULT_POLICY


@dataclass
class CheckResult:
    eligible: bool
    reasons: list[str] = field(default_factory=list)     # why not eligible
    unknown: list[str] = field(default_factory=list)     # criteria the notice did not state


def check_eligibility(n: Notice, s: StudentProfile) -> CheckResult:
    e, r = n.eligibility, CheckResult(eligible=True)
    if e.min_cgpa is not None and s.cgpa < e.min_cgpa:
        r.reasons.append(f"CGPA {s.cgpa} is below the cutoff of {e.min_cgpa}")
    if e.batches and s.batch not in e.batches:
        r.reasons.append(f"open to batch {', '.join(map(str, e.batches))}, you are {s.batch}")
    if e.branches and not any(b in s.branch.upper() or s.branch.upper() in b for b in e.branches):
        r.reasons.append(f"open to {', '.join(e.branches)}, your branch is {s.branch}")
    if e.min_10th_pct is not None and s.pct_10th < e.min_10th_pct:
        r.reasons.append(f"10th score {s.pct_10th}% is below {e.min_10th_pct}%")
    if e.min_12th_pct is not None and s.pct_12th < e.min_12th_pct:
        r.reasons.append(f"12th score {s.pct_12th}% is below {e.min_12th_pct}%")
    if e.backlogs_allowed is False and s.active_backlogs > 0:
        r.reasons.append(f"no backlogs allowed, you have {s.active_backlogs}")
    if e.min_cgpa is None:
        r.unknown.append("CGPA cutoff")
    if not e.batches:
        r.unknown.append("batch")
    r.eligible = not r.reasons
    return r


def current_floor_lpa(s: StudentProfile, policy: dict) -> float:
    """Lowest CTC the student may still apply for, given offers already held."""
    tx, mre = policy["two_x_rule"], policy["mass_recruiter_exception"]
    floor = 0.0
    for o in s.offers:
        if not tx["enabled"] or o.ctc_lpa < tx["applies_from_lpa"]:
            continue
        if mre["enabled"] and o.is_mass_recruiter and o.ctc_lpa < mre["below_lpa"]:
            floor = max(floor, mre["still_eligible_above_lpa"])
            continue
        floor = max(floor, o.ctc_lpa * tx["multiplier"])
    return floor


def policy_effects(n: Notice, s: StudentProfile, policy: dict) -> tuple[list[str], list[str]]:
    """(blockers, warnings) for applying to this notice under the placement policy."""
    blockers, warnings = [], []
    floor = current_floor_lpa(s, policy)
    if floor and n.ctc_lpa is not None and n.ctc_lpa < floor:
        blockers.append(f"your current offer limits you to drives paying at least {floor:g} LPA; "
                        f"this one pays {n.ctc_lpa:g} LPA")
    tx, mre = policy["two_x_rule"], policy["mass_recruiter_exception"]
    if n.ctc_lpa is not None and tx["enabled"] and n.ctc_lpa >= tx["applies_from_lpa"]:
        if mre["enabled"] and n.is_mass_recruiter and n.ctc_lpa < mre["below_lpa"]:
            warnings.append(f"mass-recruiter offer under {mre['below_lpa']:g} LPA: accepting it keeps you "
                            f"eligible for drives above {mre['still_eligible_above_lpa']:g} LPA")
        else:
            warnings.append(f"if you accept an offer here, you can only sit for drives paying at least "
                            f"{n.ctc_lpa * tx['multiplier']:g} LPA afterwards (2X rule)")
    if policy.get("warn_non_tech") and n.is_tech is False:
        warnings.append("non-tech role: an offer may block better tech drives; decide before applying")
    return blockers, warnings
