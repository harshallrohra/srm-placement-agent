"""The model makes the call: fill it, skip it, or your call, with a one-line recommendation.

The deterministic 2X-rule consequence is worked out in code and handed to the model,
so its advice always says what accepting an offer would lock you out of.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Optional, Protocol

import requests

from .agent import _deadline_actions, decide as rules_decide
from .models import Action, Decision, Notice, StudentProfile, Verdict
from .rules import check_eligibility, current_floor_lpa, policy_effects

DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["apply", "skip", "ask_student"]},
        "recommendation": {"type": "string"},
        "reasons": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number"},
    },
    "required": ["verdict", "recommendation", "reasons"],
}

PROMPT = """You are a placement advisor for one SRM IST student. Decide whether they should fill this
placement notice. Answer in JSON.

Student: {student}
Offers already held: {offers}
Placement policy: under the 2X rule, after accepting an offer of X LPA (X >= {from_lpa}) the student may only
sit for drives paying at least {mult}X. Mass recruiters below {mre_below} LPA are an exception.
The student's current floor: {floor}
What this offer would do: {two_x}

Facts checked by code (use them, do not recompute):
{checks}

Notice details extracted earlier: {fields}

Full notice:
\"\"\"{text}\"\"\"

Rules:
- If the checked facts say the student is NOT eligible, the verdict is "skip".
- verdict "apply" if they are eligible and it is worth it, "skip" if it would hurt them,
  "ask_student" if it is a judgement call (non-tech role, low pay that would block better drives, missing details).
- recommendation: ONE sentence starting with "Fill it:", "Skip it:" or "Your call:", mentioning the 2X effect
  when there is pay.
- reasons: 1 to 3 short reasons, each a fact from the notice or the profile.
- confidence: 0 to 1."""


class DecisionClient(Protocol):
    def decide(self, prompt: str) -> dict: ...


class OllamaDecider:
    def __init__(self, model: str = "llama3.2", host: str = "http://localhost:11434", timeout: int = 180):
        self.model, self.host, self.timeout = model, host.rstrip("/"), timeout

    def decide(self, prompt: str) -> dict:
        r = requests.post(f"{self.host}/api/chat", timeout=self.timeout, json={
            "model": self.model, "stream": False, "format": DECISION_SCHEMA, "options": {"temperature": 0},
            "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])


def two_x_effect(n: Notice, policy: dict) -> str:
    tx, mre = policy["two_x_rule"], policy["mass_recruiter_exception"]
    if n.ctc_lpa is None:
        return "no full-time CTC stated, so the 2X rule does not apply yet"
    if not tx["enabled"] or n.ctc_lpa < tx["applies_from_lpa"]:
        return f"{n.ctc_lpa:g} LPA is below {tx['applies_from_lpa']:g} LPA, so accepting it does not trigger the 2X rule"
    if mre["enabled"] and n.is_mass_recruiter and n.ctc_lpa < mre["below_lpa"]:
        return (f"mass recruiter under {mre['below_lpa']:g} LPA: accepting it still lets you sit for drives above "
                f"{mre['still_eligible_above_lpa']:g} LPA")
    return (f"accepting {n.ctc_lpa:g} LPA means you can only sit for drives paying at least "
            f"{n.ctc_lpa * tx['multiplier']:g} LPA afterwards")


def build_prompt(n: Notice, s: StudentProfile, policy: dict) -> str:
    tx, mre = policy["two_x_rule"], policy["mass_recruiter_exception"]
    floor = current_floor_lpa(s, policy)
    student = {k: getattr(s, k) for k in ("batch", "branch", "cgpa", "pct_10th", "pct_12th", "active_backlogs",
                                          "skills")}
    fields = {k: v for k, v in n.to_dict().items() if v not in (None, [], "") and k != "missing_fields"}
    elig = check_eligibility(n, s)
    blockers, warns = policy_effects(n, s, policy)
    checks = [f"- eligible: {'YES' if elig.eligible and not blockers else 'NO'}"]
    checks += [f"- not eligible because: {r}" for r in elig.reasons + blockers]
    checks += [f"- note: {w}" for w in warns]
    if elig.unknown:
        checks.append("- the notice does not state: " + ", ".join(elig.unknown))
    if n.missing_fields:
        checks.append("- missing from the notice: " + ", ".join(n.missing_fields))
    if n.is_tech is False:
        checks.append("- this is a non-tech role (sales/HR/ops)")
    return PROMPT.format(checks="\n".join(checks),student=json.dumps(student), offers=json.dumps([o.__dict__ for o in s.offers]) or "none",
                         from_lpa=tx["applies_from_lpa"], mult=tx["multiplier"], mre_below=mre["below_lpa"],
                         floor=f"{floor:g} LPA" if floor else "none (no offer yet)", two_x=two_x_effect(n, policy),
                         fields=json.dumps(fields, default=str), text=n.raw_text[:5000])


def decide_with_ai(n: Notice, s: StudentProfile, policy: dict, now: datetime,
                   client: Optional[DecisionClient]) -> Decision:
    """AI verdict and advice for new job notices; follow-ups, events and information keep the agent's own handling."""
    base = rules_decide(n, s, policy, now)
    if n.kind != "new_opportunity" or client is None:
        base.recommendation = _plain_advice(base)
        return base
    if n.apply_by and n.apply_by < now:
        base.recommendation = "Skip it: the deadline has passed."
        return base
    try:
        out = client.decide(build_prompt(n, s, policy))
        verdict = Verdict(out["verdict"])
    except Exception:                       # model down or odd answer: keep the agent's own decision
        base.recommendation = _plain_advice(base)
        return base

    actions: list[Action] = []
    if verdict is not Verdict.SKIP:
        actions += _deadline_actions(n, now, "Apply")
        url = n.form_url or n.apply_url
        if url:
            actions.append(Action("fill_form", f"Fill the {n.company or ''} form for me".replace("  ", " "),
                                  requires_approval=True, payload={"url": url}))
    warnings = list(base.warnings)
    effect = two_x_effect(n, policy)
    if n.ctc_lpa is not None and effect not in " ".join(warnings):
        warnings.append(effect)
    reasons = [str(r) for r in (out.get("reasons") or []) if str(r).strip()][:3]
    rec = str(out.get("recommendation", "")).strip()
    head = {Verdict.APPLY: "Fill it", Verdict.SKIP: "Skip it", Verdict.ASK_STUDENT: "Your call"}[verdict]
    if len(rec.rstrip(":").split()) < 3:                 # an empty or one-word answer: say it plainly
        rec = f"{head}: {reasons[0]}" if reasons else head
    return Decision(n, verdict, reasons, warnings, actions, recommendation=rec, decided_by="ai",
                    confidence=out.get("confidence"))


def _plain_advice(d: Decision) -> str:
    head = {Verdict.APPLY: "Fill it", Verdict.SKIP: "Skip it", Verdict.ASK_STUDENT: "Your call"}[d.verdict]
    return f"{head}: {d.reasons[0]}" if d.reasons else head
