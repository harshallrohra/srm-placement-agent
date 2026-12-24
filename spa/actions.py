"""Executors for safe actions, and the approval queue for risky ones.

Calendar entries are written as standard .ics files, which Google Calendar,
Apple Calendar and Outlook can all import. Direct Google Calendar sync is a
later stage.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from .models import Action, Decision, Verdict
from .notify import gcal_link


def _ics_time(dt: datetime) -> str:
    return dt.strftime("%Y%m%dT%H%M%S")


def write_ics(out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)

    def run(a: Action, d: Decision) -> None:
        start = datetime.fromisoformat(a.payload["start"])
        end = start + timedelta(minutes=a.payload.get("minutes", 30))
        body = "\r\n".join([
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//srm-placement-agent//EN",
            "BEGIN:VEVENT", f"UID:{uuid.uuid4()}",
            f"DTSTART;TZID=Asia/Kolkata:{_ics_time(start)}", f"DTEND;TZID=Asia/Kolkata:{_ics_time(end)}",
            f"SUMMARY:{a.summary}",
            "BEGIN:VALARM", "TRIGGER:-PT12H", "ACTION:DISPLAY", f"DESCRIPTION:{a.summary}", "END:VALARM",
            "END:VEVENT", "END:VCALENDAR", ""])
        path = out_dir / f"{d.notice.notice_id}-{start:%Y%m%d%H%M}.ics"
        path.write_text(body)
        a.payload["file"] = str(path)
    return run


def queue_for_approval(decisions: list[Decision], path: Path) -> list[dict]:
    pending = [{"id": f"{d.notice.notice_id}:{i}", "notice_id": d.notice.notice_id, "kind": a.kind,
                "summary": a.summary, "payload": a.payload}
               for d in decisions for i, a in enumerate(d.actions) if a.status == "waiting_approval"]
    path.write_text(json.dumps(pending, indent=2))
    return pending


def digest(decisions: list[Decision], floor_lpa: float) -> str:
    """Short daily summary: what to do, what was skipped and why."""
    lines = ["SRM Placement Agent – daily summary", ""]
    if floor_lpa:
        lines += [f"Your offers limit you to drives paying at least {floor_lpa:g} LPA.", ""]
    groups = [(Verdict.APPLY, "APPLY"), (Verdict.ASK_STUDENT, "NEEDS YOUR CALL"), (Verdict.SKIP, "SKIPPED")]
    for verdict, title in groups:
        items = [d for d in decisions if d.verdict is verdict]
        if not items:
            continue
        lines.append(f"{title} ({len(items)})")
        for d in sorted(items, key=lambda x: x.notice.apply_by or datetime.max):
            n = d.notice
            pay = f"{n.ctc_lpa:g} LPA" if n.ctc_lpa else (f"₹{n.stipend_per_month:,}/month" if n.stipend_per_month else "pay not stated")
            when = f", apply by {n.apply_by:%d %b %I:%M %p}" if n.apply_by else ""
            lines.append(f"- {n.company or n.notice_id} – {n.role or '?'} ({pay}{when})")
            for r in d.reasons:
                lines.append(f"    why: {r}")
            for w in d.warnings:
                lines.append(f"    note: {w}")
            if verdict is not Verdict.SKIP and n.apply_by:
                lines.append(f"    add deadline to Google Calendar: "
                             f"{gcal_link(f'Apply: {n.company} – {n.role}', n.apply_by - timedelta(hours=2), 120)}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
