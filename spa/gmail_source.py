"""Read placement notices straight from Gmail over IMAP.

Uses a Gmail *app password* (Google Account -> Security -> App passwords), so
no Google Cloud project is needed. Only mails from the configured senders or
with placement keywords in the subject are read, and each mail is processed
once (seen message ids are kept in a small state file).
"""
from __future__ import annotations

import email
import imaplib
import json
import re
from datetime import date, timedelta
from email.header import decode_header, make_header
from email.message import Message
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Iterable

DEFAULT_KEYWORDS = ("placement", "recruitment", "hiring", "drive", "internship", "shortlist", "career centre")


class _TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "p", "div", "tr", "li"):
            self.parts.append("\n")


def html_to_text(html: str) -> str:
    p = _TextOnly()
    p.feed(html)
    return re.sub(r"\n\s*\n+", "\n\n", "".join(p.parts)).strip()


def body_text(msg: Message) -> str:
    """Plain-text body; falls back to the HTML part converted to text."""
    plain, html = None, None
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        if part.get_content_maintype() == "multipart" or part.get_filename():
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if part.get_content_type() == "text/plain" and plain is None:
            plain = text
        elif part.get_content_type() == "text/html" and html is None:
            html = text
    return (plain or (html_to_text(html) if html else "")).strip()


def _subject(msg: Message) -> str:
    return str(make_header(decode_header(msg.get("Subject", ""))))


def is_placement_mail(sender: str, subject: str, senders: Iterable[str], keywords: Iterable[str]) -> bool:
    s, subj = sender.lower(), subject.lower()
    return any(x.lower() in s for x in senders) or any(k in subj for k in keywords)


def fetch_notices(user: str, app_password: str, out_dir: Path, state_path: Path,
                  senders: Iterable[str] = (), keywords: Iterable[str] = DEFAULT_KEYWORDS,
                  days: int = 3, imap_factory: Callable[[], imaplib.IMAP4] | None = None) -> list[Path]:
    """Save new placement mails from the last `days` days as .txt notices; return the new files."""
    out_dir.mkdir(parents=True, exist_ok=True)
    seen = set(json.loads(state_path.read_text())) if state_path.exists() else set()
    imap = imap_factory() if imap_factory else imaplib.IMAP4_SSL("imap.gmail.com")
    imap.login(user, app_password)
    try:
        imap.select("INBOX", readonly=True)            # read-only: never marks mails as read
        since = (date.today() - timedelta(days=days)).strftime("%d-%b-%Y")
        _, data = imap.search(None, f'(SINCE "{since}")')
        new_files = []
        for num in (data[0].split() if data and data[0] else []):
            _, msg_data = imap.fetch(num, "(RFC822)")
            msg = email.message_from_bytes(msg_data[0][1])
            mid = (msg.get("Message-ID") or num.decode()).strip()
            if mid in seen:
                continue
            sender, subject = msg.get("From", ""), _subject(msg)
            seen.add(mid)
            if not is_placement_mail(sender, subject, senders, keywords):
                continue
            safe = re.sub(r"[^A-Za-z0-9]+", "_", subject)[:50].strip("_") or "notice"
            path = out_dir / f"{date.today():%Y%m%d}_{num.decode()}_{safe}.txt"
            path.write_text(f"Subject: {subject}\nFrom: {sender}\n\n{body_text(msg)}\n")
            new_files.append(path)
        state_path.write_text(json.dumps(sorted(seen)))
        return new_files
    finally:
        try:
            imap.logout()
        except Exception:
            pass
