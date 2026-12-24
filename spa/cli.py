"""Command line.

  python -m spa run --notices samples/notices --profile profile.yaml      # process a folder of notices
  python -m spa run --gmail --profile profile.yaml --telegram             # read Gmail, send summary to Telegram
  python -m spa pending                                                   # list actions waiting for approval
  python -m spa approve <id> --profile profile.yaml                       # approve one
  python -m spa reject <id>                                               # reject one

Secrets come from environment variables or a .env file (git-ignored):
  GMAIL_USER, GMAIL_APP_PASSWORD, PLACEMENT_SENDERS (comma-separated),
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

import yaml

from . import approvals
from .actions import digest, queue_for_approval, write_ics
from .agent import Agent
from .extract_llm import OllamaClient
from .models import Offer, StudentProfile
from .rules import current_floor_lpa, load_policy


def load_env(path: Path = Path(".env")) -> None:
    """Minimal .env reader: KEY=value lines; real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load_profile(path: Path) -> StudentProfile:
    data = yaml.safe_load(path.read_text())
    data["offers"] = [Offer(**o) for o in data.get("offers", [])]
    return StudentProfile(**data)


def _need(name: str) -> str:
    v = os.environ.get(name)
    if not v:
        sys.exit(f"Missing {name}. Put it in .env (see .env.example).")
    return v


def cmd_run(args) -> int:
    profile = load_profile(args.profile)
    policy = load_policy(args.policy)
    out = args.out
    if args.gmail:
        from .gmail_source import fetch_notices
        notices_dir = out / "inbox"
        senders = [s.strip() for s in os.environ.get("PLACEMENT_SENDERS", "").split(",") if s.strip()]
        files = fetch_notices(_need("GMAIL_USER"), _need("GMAIL_APP_PASSWORD"), notices_dir,
                              out / "gmail_seen.json", senders=senders, days=args.days)
        print(f"Gmail: {len(files)} new placement mail(s).", file=sys.stderr)
    else:
        if args.notices is None:
            sys.exit("Give --notices <folder> or --gmail.")
        notices_dir = args.notices
        files = sorted(f for f in notices_dir.iterdir() if f.suffix in {".txt", ".eml"})

    llm = None
    if not args.no_llm:
        client = OllamaClient(model=args.model)
        if client.available():
            llm = client
        else:
            print("Ollama not reachable on localhost:11434 – using rules only.", file=sys.stderr)
    now = datetime.fromisoformat(args.now) if args.now else datetime.now()
    agent = Agent(profile, policy, out, llm=llm, dry_run=args.dry_run, clock=lambda: now,
                  executors={"calendar_event": write_ics(out / "calendar")})

    decisions = [agent.handle(f.stem, f.read_text(errors="ignore")) for f in files]
    pending_path = out / "pending_approvals.json"
    tmp = out / "_new_pending.json"
    queued = queue_for_approval(decisions, tmp)
    tmp.unlink(missing_ok=True)
    existing = approvals.load(pending_path)
    known = {i["id"] for i in existing}
    approvals.save(pending_path, existing + [q for q in queued if q["id"] not in known])
    (out / "last_notices_dir.txt").write_text(str(notices_dir.resolve()))

    summary = digest(decisions, current_floor_lpa(profile, policy)) if decisions else "No new placement notices.\n"
    pending = approvals.load(pending_path)
    if pending:
        summary += f"\n{len(pending)} action(s) waiting for your approval – run: python -m spa pending\n"
    (out / "digest.txt").write_text(summary)
    print(summary)
    if args.telegram and decisions:
        from .notify import send_telegram
        send_telegram(_need("TELEGRAM_BOT_TOKEN"), _need("TELEGRAM_CHAT_ID"), summary)
        print("Summary sent to Telegram.", file=sys.stderr)
    return 0


def cmd_pending(args) -> int:
    items = approvals.load(args.out / "pending_approvals.json")
    if not items:
        print("Nothing waiting for approval.")
    for i in items:
        print(f"{i['id']:<35} {i['kind']:<14} {i['summary']}")
    return 0


def cmd_decide(args, approve: bool) -> int:
    profile = load_profile(args.profile) if args.profile else StudentProfile("", "", "", 0, "", 0, 0, 0)
    last = args.out / "last_notices_dir.txt"
    notices_dir = Path(last.read_text()) if last.exists() else Path("samples/notices")
    try:
        item = approvals.decide(args.out / "pending_approvals.json", args.id, approve, profile, notices_dir, args.out)
    except KeyError as e:
        sys.exit(str(e))
    print(f"{item['status']}: {item['summary']}")
    if item.get("result"):
        print(f"  -> {item['result']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    load_env()
    p = argparse.ArgumentParser(prog="spa", description="SRM placement agent")
    p.add_argument("--out", type=Path, default=Path("out"), help="output folder (default: out)")
    sub = p.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="process placement notices")
    run.add_argument("--notices", type=Path, help="folder of .txt or .eml notices")
    run.add_argument("--gmail", action="store_true", help="read new placement mails from Gmail")
    run.add_argument("--days", type=int, default=3, help="with --gmail: how many days back to look")
    run.add_argument("--profile", type=Path, required=True)
    run.add_argument("--policy", type=Path, default=None)
    run.add_argument("--model", default="llama3.2", help="Ollama model name")
    run.add_argument("--no-llm", action="store_true", help="rules only, no language model")
    run.add_argument("--dry-run", action="store_true", help="decide but take no actions")
    run.add_argument("--telegram", action="store_true", help="send the summary to Telegram")
    run.add_argument("--now", default=None, help="pretend the time is this ISO date-time (demos/tests)")

    sub.add_parser("pending", help="list actions waiting for approval")
    for name in ("approve", "reject"):
        sp = sub.add_parser(name, help=f"{name} a pending action")
        sp.add_argument("id")
        sp.add_argument("--profile", type=Path, default=None)

    args = p.parse_args(argv)
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "pending":
        return cmd_pending(args)
    return cmd_decide(args, approve=(args.cmd == "approve"))


if __name__ == "__main__":
    raise SystemExit(main())
