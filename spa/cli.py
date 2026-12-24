"""Command line: python -m spa run --notices samples/notices --profile profile.example.yaml"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import yaml

from .actions import digest, queue_for_approval, write_ics
from .agent import Agent
from .extract_llm import OllamaClient
from .models import Offer, StudentProfile
from .rules import current_floor_lpa, load_policy


def load_profile(path: Path) -> StudentProfile:
    data = yaml.safe_load(path.read_text())
    data["offers"] = [Offer(**o) for o in data.get("offers", [])]
    return StudentProfile(**data)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="spa", description="SRM placement agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="process placement notices")
    run.add_argument("--notices", type=Path, required=True, help="folder of .txt or .eml notices")
    run.add_argument("--profile", type=Path, required=True)
    run.add_argument("--policy", type=Path, default=None)
    run.add_argument("--out", type=Path, default=Path("out"))
    run.add_argument("--model", default="llama3.2", help="Ollama model name")
    run.add_argument("--no-llm", action="store_true", help="rules only, no language model")
    run.add_argument("--dry-run", action="store_true", help="decide but take no actions")
    run.add_argument("--now", default=None, help="pretend the time is this ISO date-time (for demos/tests)")
    args = p.parse_args(argv)

    profile = load_profile(args.profile)
    policy = load_policy(args.policy)
    llm = None
    if not args.no_llm:
        client = OllamaClient(model=args.model)
        if client.available():
            llm = client
        else:
            print("Ollama not reachable on localhost:11434 – using rules only.", file=sys.stderr)
    now = datetime.fromisoformat(args.now) if args.now else datetime.now()
    agent = Agent(profile, policy, args.out, llm=llm, dry_run=args.dry_run, clock=lambda: now,
                  executors={"calendar_event": write_ics(args.out / "calendar")})

    files = sorted(f for f in args.notices.iterdir() if f.suffix in {".txt", ".eml"})
    decisions = [agent.handle(f.stem, f.read_text(errors="ignore")) for f in files]
    pending = queue_for_approval(decisions, args.out / "pending_approvals.json")
    summary = digest(decisions, current_floor_lpa(profile, policy))
    (args.out / "digest.txt").write_text(summary)
    print(summary)
    if pending:
        print(f"{len(pending)} action(s) waiting for your approval: {args.out / 'pending_approvals.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
