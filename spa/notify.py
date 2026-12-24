"""Getting the summary to the student: Telegram, plus one-click Google Calendar links."""
from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import urlencode

import requests

TELEGRAM_LIMIT = 4000   # Telegram allows 4096 characters per message; keep a margin


def gcal_link(title: str, start: datetime, minutes: int = 30, details: str = "") -> str:
    """A link that opens Google Calendar with the event filled in (no login setup or API key needed)."""
    end = start + timedelta(minutes=minutes)
    fmt = "%Y%m%dT%H%M%S"
    return "https://calendar.google.com/calendar/render?" + urlencode({
        "action": "TEMPLATE", "text": title, "dates": f"{start:{fmt}}/{end:{fmt}}",
        "ctz": "Asia/Kolkata", "details": details})


def split_message(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    chunks, current = [], ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > limit and current:
            chunks.append(current)
            current = ""
        current += line
    if current:
        chunks.append(current)
    return chunks


def send_telegram(token: str, chat_id: str, text: str, session=None) -> int:
    """Send the summary to a Telegram chat through a bot. Returns the number of messages sent."""
    http = session or requests
    sent = 0
    for chunk in split_message(text):
        r = http.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True}, timeout=20)
        r.raise_for_status()
        sent += 1
    return sent
