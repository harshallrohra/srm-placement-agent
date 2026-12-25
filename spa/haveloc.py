"""Read your Haveloc drive chats and notices through your own signed-in browser.

Uses a browser profile kept on your laptop (~/.spa/browser). The first time, a browser window opens
on Haveloc and you sign in yourself; after that the agent reuses the session. It only reads.

Haveloc names each chat group after a drive ("Infosys - System Engineer (Trainee) - Round 1"), so the
list of groups doubles as the list of drives you are in.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable, Optional

from .briefing import Message, redact

BASE = "https://placements.haveloc.com"
Feed = Callable[[str], None]


class NeedsSignIn(RuntimeError):
    pass


def _open(user_data_dir: Path, headless: bool):
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    ctx = pw.chromium.launch_persistent_context(str(user_data_dir), headless=headless)
    return pw, ctx, ctx.new_page()


def _signed_in(page) -> bool:
    return "login" not in page.url and "signin" not in page.url and page.locator("text=Sign in").count() == 0


def read_chats(user_data_dir: Path, groups: int = 12, per_group: int = 120, headless: bool = True,
               feed: Feed = print) -> tuple[list[str], list[Message]]:
    """(drive names, messages). Raises NeedsSignIn if the saved session has expired."""
    user_data_dir.mkdir(parents=True, exist_ok=True)
    pw, ctx, page = _open(user_data_dir, headless)
    try:
        page.goto(f"{BASE}/chat", timeout=45000)
        page.wait_for_timeout(4000)
        if not _signed_in(page) or page.locator(".chat-inbox-panel__list").count() == 0:
            raise NeedsSignIn("Sign in to Haveloc in the agent's browser (python -m spa haveloc-login).")
        rows = page.locator(".chat-inbox-panel__list .chat-inbox-row")
        drives, messages = [], []
        for i in range(min(rows.count(), groups)):
            row = rows.nth(i)
            lines = [x.strip() for x in row.inner_text().split("\n") if x.strip()]
            name = lines[1] if len(lines) > 1 else lines[0]
            drives.append(name)
            row.click()
            page.wait_for_timeout(2500)
            texts = page.locator(".chat-message-row").evaluate_all(
                "rs => rs.map(r => [...r.querySelectorAll('.chat-bubble__text')].map(x => x.innerText).join(' '))")
            texts = [t for t in texts if t.strip()][-per_group:]
            messages += [Message(redact(t), "haveloc chat", name) for t in texts]
            feed(f"Read {len(texts)} messages from '{name}'")
        return drives, messages
    finally:
        ctx.close()
        pw.stop()


def read_notices(user_data_dir: Path, limit: int = 40, headless: bool = True, feed: Feed = print) -> list[tuple[str, str]]:
    """Latest notices as (id, text) with a 'Posted:' line, ready for the agent."""
    pw, ctx, page = _open(user_data_dir, headless)
    try:
        page.goto(f"{BASE}/notice", timeout=45000)
        page.wait_for_timeout(4000)
        if page.locator(".notice-item").count() == 0:
            raise NeedsSignIn("Sign in to Haveloc in the agent's browser (python -m spa haveloc-login).")
        out = []
        items = page.locator(".notice-item")
        for i in range(min(items.count(), limit)):
            title = items.nth(i).locator(".notice-item-title").inner_text().strip()
            if re.match(r"(?i)^(update:|successfully applied|job application)", title):
                continue                                   # Haveloc's own status messages
            items.nth(i).click()
            page.wait_for_timeout(900)
            panel = page.locator('[aria-label^="Notice:"]')
            if panel.count() == 0:
                continue
            body = panel.first.inner_text()
            m = re.search(r"\b(\d{2}/\d{2}/\d{4})\b", body)
            posted = m.group(1) if m else ""
            text = f"{title}\nPosted: {posted}\n\n" + body.split("\n", 1)[-1]
            out.append((f"haveloc_{re.sub(r'[^a-z0-9]+', '_', title.lower())[:50]}", text))
        feed(f"Read {len(out)} notices from Haveloc")
        return out
    finally:
        ctx.close()
        pw.stop()


def login(user_data_dir: Path) -> None:
    """Open a visible browser on Haveloc so you can sign in once; close the window when done."""
    pw, ctx, page = _open(user_data_dir, headless=False)
    page.goto(BASE)
    print("Sign in to Haveloc in the window that opened, then close it.")
    try:
        page.wait_for_event("close", timeout=0)
    finally:
        ctx.close()
        pw.stop()


def save(out: Path, drives: list[str], messages: list[Message]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "haveloc_drives.json").write_text(json.dumps(drives, indent=1))
    (out / "haveloc_chat.json").write_text(json.dumps([m.__dict__ for m in messages], indent=1))


def load(out: Path) -> tuple[list[str], list[Message]]:
    d, m = out / "haveloc_drives.json", out / "haveloc_chat.json"
    drives = json.loads(d.read_text()) if d.exists() else []
    msgs = [Message(**x) for x in json.loads(m.read_text())] if m.exists() else []
    return drives, msgs
