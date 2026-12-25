"""Command line.

  python -m spa run --notices samples/notices --profile profile.yaml      # process a folder of notices
  python -m spa run --gmail --profile profile.yaml --telegram             # read Gmail, send summary to Telegram
  python -m spa pending                                                   # list actions waiting for approval
  python -m spa approve <id> --profile profile.yaml                       # approve one
  python -m spa reject <id>                                               # reject one
  python -m spa web --profile profile.yaml                                # dashboard at http://127.0.0.1:8000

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

from . import approvals, pipeline
from .models import Offer, StudentProfile
from .rules import load_policy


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
        try:
            notices_dir, files = pipeline.gmail_files(out, args.days)
        except RuntimeError as e:
            sys.exit(str(e))
        print(f"Gmail: {len(files)} new placement mail(s).", file=sys.stderr)
    else:
        if args.notices is None:
            sys.exit("Give --notices <folder> or --gmail.")
        notices_dir, files = args.notices, pipeline.notice_files(args.notices)
    now = datetime.fromisoformat(args.now) if args.now else datetime.now()
    result = pipeline.run(profile, policy, files, notices_dir, out,
                          llm=pipeline.pick_llm(not args.no_llm, args.model), dry_run=args.dry_run, now=now)
    print(result.summary)
    if args.telegram and result.decisions:
        from .notify import send_telegram
        send_telegram(_need("TELEGRAM_BOT_TOKEN"), _need("TELEGRAM_CHAT_ID"), result.summary)
        print("Summary sent to Telegram.", file=sys.stderr)
    return 0


def cmd_web(args) -> int:
    import uvicorn
    from .web import create_app
    app = create_app(load_profile(args.profile), load_policy(args.policy), args.out,
                     samples_dir=Path("samples/notices"), use_llm=not args.no_llm, model=args.model,
                     mode=args.mode, headless_browser=args.headless, ai_briefing=args.ai_briefing)
    print(f"Dashboard: http://127.0.0.1:{args.port}  ({args.mode} mode, Ctrl+C to stop)")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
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

    web = sub.add_parser("web", help="open the dashboard in your browser")
    web.add_argument("--profile", type=Path, required=True)
    web.add_argument("--policy", type=Path, default=None)
    web.add_argument("--port", type=int, default=8000)
    web.add_argument("--no-llm", action="store_true")
    web.add_argument("--model", default="llama3.2")
    web.add_argument("--mode", choices=["ai", "checked"], default="ai",
                     help="ai: the model reads, decides and fills forms; checked: verified, rule-led")
    web.add_argument("--headless", action="store_true", help="hide the browser while the agent fills forms")
    web.add_argument("--ai-briefing", action="store_true",
                     help="let the model rewrite briefing facts (try with a larger model, e.g. --model llama3.1)")

    sub.add_parser("haveloc-login", help="sign in to Haveloc once in the agent's browser")

    sub.add_parser("pending", help="list actions waiting for approval")
    for name in ("approve", "reject"):
        sp = sub.add_parser(name, help=f"{name} a pending action")
        sp.add_argument("id")
        sp.add_argument("--profile", type=Path, default=None)

    args = p.parse_args(argv)
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "web":
        return cmd_web(args)
    if args.cmd == "pending":
        return cmd_pending(args)
    if args.cmd == "haveloc-login":
        from .haveloc import login
        login(Path.home() / ".spa" / "browser")
        return 0
    return cmd_decide(args, approve=(args.cmd == "approve"))


if __name__ == "__main__":
    raise SystemExit(main())
