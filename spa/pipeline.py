"""One run of the agent, shared by the command line and the web dashboard."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from . import approvals
from .actions import digest, queue_for_approval, write_ics
from .agent import Agent
from .extract_llm import LLMClient, OllamaClient
from .models import Decision, StudentProfile, Verdict
from .notify import gcal_link
from .rules import current_floor_lpa


@dataclass
class RunResult:
    decisions: list[Decision]
    summary: str
    new_pending: int


def notice_files(folder: Path) -> list[Path]:
    return sorted(f for f in folder.iterdir() if f.suffix in {".txt", ".eml"})


def gmail_files(out: Path, days: int) -> tuple[Path, list[Path]]:
    from .gmail_source import fetch_notices
    user, pw = os.environ.get("GMAIL_USER"), os.environ.get("GMAIL_APP_PASSWORD")
    if not user or not pw:
        raise RuntimeError("GMAIL_USER and GMAIL_APP_PASSWORD are not set (see .env.example)")
    senders = [s.strip() for s in os.environ.get("PLACEMENT_SENDERS", "").split(",") if s.strip()]
    inbox = out / "inbox"
    return inbox, fetch_notices(user, pw, inbox, out / "gmail_seen.json", senders=senders, days=days)


def pick_llm(use_llm: bool, model: str) -> Optional[LLMClient]:
    if not use_llm:
        return None
    client = OllamaClient(model=model)
    if client.available():
        return client
    print("Ollama not reachable on localhost:11434 – using rules only.", file=sys.stderr)
    return None


def decision_to_dict(d: Decision) -> dict:
    n = d.notice
    item = {
        "notice_id": n.notice_id, "company": n.company, "role": n.role, "ctc_lpa": n.ctc_lpa,
        "stipend_per_month": n.stipend_per_month, "job_type": n.job_type.value,
        "apply_by": n.apply_by.isoformat() if n.apply_by else None,
        "visit_date": n.visit_date.isoformat() if n.visit_date else None,
        "verdict": d.verdict.value, "reasons": d.reasons, "warnings": d.warnings, "gcal": None,
        "kind": n.kind, "title": n.title, "link": n.apply_url,
        "recommendation": d.recommendation, "decided_by": d.decided_by, "confidence": d.confidence,
        "fill_action": next((f"{n.notice_id}:{i}" for i, a in enumerate(d.actions) if a.kind == "fill_form"), None),
    }
    if d.verdict is not Verdict.SKIP and n.apply_by:
        what = n.role or (n.title or "")[:60]
        item["gcal"] = gcal_link(f"{n.company or 'Placement'} – {what}", n.apply_by - timedelta(hours=2), 120)
    return item


def pick_decider(llm: Optional[LLMClient], model: str):
    if llm is None:
        return None
    from .ai_decide import OllamaDecider
    return OllamaDecider(model=model)


def run(profile: StudentProfile, policy: dict, files: list[Path], notices_dir: Path, out: Path,
        llm: Optional[LLMClient] = None, dry_run: bool = False, now: Optional[datetime] = None,
        mode: str = "checked", decider=None) -> RunResult:
    out.mkdir(parents=True, exist_ok=True)
    now = now or datetime.now()
    agent = Agent(profile, policy, out, llm=llm, dry_run=dry_run, clock=lambda: now,
                  executors={"calendar_event": write_ics(out / "calendar")}, mode=mode, decider=decider)
    decisions = [agent.handle(f.stem, f.read_text(errors="ignore")) for f in files]

    pending_path, tmp = out / "pending_approvals.json", out / "_new_pending.json"
    queued = queue_for_approval(decisions, tmp)
    tmp.unlink(missing_ok=True)
    existing = approvals.load(pending_path)
    known = {i["id"] for i in existing}
    fresh = [q for q in queued if q["id"] not in known]
    approvals.save(pending_path, existing + fresh)
    (out / "last_notices_dir.txt").write_text(str(notices_dir.resolve()))

    # decisions.json keeps the latest verdict per notice, so the dashboard can show history across runs
    store = out / "decisions.json"
    saved = {d["notice_id"]: d for d in (json.loads(store.read_text()) if store.exists() else [])}
    for d in decisions:
        saved[d.notice.notice_id] = decision_to_dict(d)
    store.write_text(json.dumps(list(saved.values()), indent=2))

    summary = digest(decisions, current_floor_lpa(profile, policy)) if decisions else "No new placement notices.\n"
    pending = approvals.load(pending_path)
    if pending:
        summary += f"\n{len(pending)} action(s) waiting for your approval – run: python -m spa pending\n"
    (out / "digest.txt").write_text(summary)
    return RunResult(decisions, summary, len(fresh))
