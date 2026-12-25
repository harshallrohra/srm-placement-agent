"""The agent: read -> understand -> check -> decide -> act (with approval) -> notify.

Safe actions (calendar entry, reminder) run straight away. Anything that
submits something on the student's behalf (filling a form, sending a resume)
waits for approval. Every step is written to an audit log.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from .extract_llm import LLMClient, extract
from .models import Action, Decision, Notice, StudentProfile, Verdict
from .rules import check_eligibility, policy_effects

SAFE_ACTIONS = {"calendar_event", "reminder", "notify"}


def _deadline_actions(n: Notice, now: datetime, what: str) -> list[Action]:
    if not n.apply_by:
        return []
    label = n.company or n.title or n.notice_id
    return [Action("calendar_event", f"Deadline: {label} – {what}",
                   payload={"start": n.apply_by.isoformat(), "minutes": 30}),
            Action("reminder", f"{what} for {label} before {n.apply_by:%d %b, %I:%M %p}",
                   payload={"at": max(now, n.apply_by - timedelta(hours=3)).isoformat()})]


def decide_non_job(n: Notice, now: datetime) -> Decision:
    """Portal posts that are not new job notices: follow-ups, competitions, events, information."""
    if n.kind == "general":
        return Decision(n, Verdict.SKIP, ["information only, nothing to do"], [], [])
    if n.apply_by and n.apply_by < now:
        return Decision(n, Verdict.SKIP, [f"deadline passed ({n.apply_by:%d %b %Y %H:%M})"], [], [])
    if n.kind == "registration_step":
        actions = _deadline_actions(n, now, "Complete registration")
        url = n.form_url or n.apply_url
        if url:
            actions.append(Action("fill_form", f"Open the {n.company or ''} registration link".replace("  ", " "),
                                  requires_approval=True, payload={"url": url}))
        reason = "next step for a drive you applied to: miss it and you drop out of the process"
        return Decision(n, Verdict.APPLY, [reason], [], actions)
    if n.kind == "competition":
        return Decision(n, Verdict.ASK_STUDENT, ["competition, not a job drive: optional (may give PPIs)"], [],
                        _deadline_actions(n, now, "Register"))
    return Decision(n, Verdict.ASK_STUDENT, ["event (talk, session or test): attend if you are in this drive"], [],
                    _deadline_actions(n, now, "Sign up"))


def decide(n: Notice, s: StudentProfile, policy: dict, now: datetime) -> Decision:
    reasons, warnings, actions = [], [], []
    if n.kind != "new_opportunity":
        return decide_non_job(n, now)

    if n.missing_fields:
        reasons.append("the notice does not state: " + ", ".join(n.missing_fields))
        actions.append(Action("notify", f"Ask the placement cell / check Haveloc for: "
                                        f"{', '.join(n.missing_fields)} ({n.company or n.notice_id})"))
        return Decision(n, Verdict.ASK_STUDENT, reasons, warnings, actions)

    if n.apply_by and n.apply_by < now:
        return Decision(n, Verdict.SKIP, [f"deadline passed ({n.apply_by:%d %b %Y %H:%M})"], warnings, [])

    elig = check_eligibility(n, s)
    if not elig.eligible:
        return Decision(n, Verdict.SKIP, elig.reasons, warnings, [])

    blockers, pol_warn = policy_effects(n, s, policy)
    warnings += pol_warn
    if blockers:
        return Decision(n, Verdict.SKIP, blockers, warnings, [])
    if elig.unknown:
        warnings.append("not stated in notice: " + ", ".join(elig.unknown))

    verdict = Verdict.ASK_STUDENT if n.is_tech is False else Verdict.APPLY
    reasons.append("eligible on every stated criterion")
    if verdict is Verdict.ASK_STUDENT:
        reasons.append("non-tech role: your call")

    if n.apply_by:
        actions.append(Action("calendar_event", f"Deadline: {n.company} – {n.role}",
                              payload={"start": n.apply_by.isoformat(), "minutes": 30}))
        remind_at = max(now, n.apply_by - timedelta(hours=24))
        actions.append(Action("reminder", f"Apply to {n.company} before {n.apply_by:%d %b, %I:%M %p}",
                              payload={"at": remind_at.isoformat()}))
    if n.visit_date:
        actions.append(Action("calendar_event", f"Campus visit: {n.company}",
                              payload={"start": datetime.combine(n.visit_date, datetime.min.time()).replace(hour=9).isoformat(),
                                       "minutes": 480}))
    if verdict is Verdict.APPLY:
        actions.append(Action("tailor_resume", f"Tailor resume for {n.company} – {n.role}", requires_approval=True))
        if n.form_url:
            actions.append(Action("fill_form", f"Fill the registration form for {n.company}",
                                  requires_approval=True, payload={"url": n.form_url}))
    return Decision(n, verdict, reasons, warnings, actions)


class Agent:
    def __init__(self, profile: StudentProfile, policy: dict, out_dir: Path,
                 llm: Optional[LLMClient] = None, dry_run: bool = False,
                 clock: Callable[[], datetime] = datetime.now,
                 executors: Optional[dict] = None, mode: str = "checked", decider=None):
        """mode="ai": the model's reading is trusted fully and the model makes the call (needs llm and decider).
        mode="checked": model output is verified against the text and rules make the call."""
        self.profile, self.policy, self.llm, self.dry_run, self.clock = profile, policy, llm, dry_run, clock
        self.mode, self.decider = mode, decider
        self.out = out_dir
        self.out.mkdir(parents=True, exist_ok=True)
        self.audit_path = self.out / "audit.jsonl"
        self.executors = executors or {}

    def _audit(self, event: str, **data) -> None:
        with self.audit_path.open("a") as f:
            f.write(json.dumps({"ts": self.clock().isoformat(timespec="seconds"), "event": event, **data},
                               default=str) + "\n")

    def handle(self, notice_id: str, text: str) -> Decision:
        year = self.clock().year if self.clock().month < 7 else self.clock().year + 1
        ai = self.mode == "ai"
        n = extract(notice_id, text, self.llm, year=year, trust="full" if ai else "checked")
        self._audit("extracted", notice=n.to_dict())
        if ai:
            from .ai_decide import decide_with_ai          # imported here: ai_decide builds on this module
            d = decide_with_ai(n, self.profile, self.policy, self.clock(), self.decider)
        else:
            d = decide(n, self.profile, self.policy, self.clock())
        if not d.recommendation:
            head = {Verdict.APPLY: "Fill it", Verdict.SKIP: "Skip it", Verdict.ASK_STUDENT: "Your call"}[d.verdict]
            d.recommendation = f"{head}: {d.reasons[0]}" if d.reasons else head
        self._audit("decided", notice_id=notice_id, verdict=d.verdict.value, reasons=d.reasons, warnings=d.warnings,
                    by=d.decided_by, recommendation=d.recommendation)
        for a in d.actions:
            self._run(a, d)
        return d

    def _run(self, a: Action, d: Decision) -> None:
        if a.requires_approval:
            a.status = "waiting_approval"
        elif self.dry_run:
            a.status = "skipped"
        elif a.kind in self.executors:
            try:
                self.executors[a.kind](a, d)
                a.status = "done"
            except Exception as exc:                  # one failed action must not stop the rest
                a.status = "failed"
                a.payload["error"] = str(exc)
        else:
            a.status = "done"
        self._audit("action", notice_id=d.notice.notice_id, action=asdict(a))
