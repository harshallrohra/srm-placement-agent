"""'What you need to know today': useful facts pulled out of placement chats and notices.

Sources: Haveloc drive chats, WhatsApp group exports (Export chat → Without media) and anything
pasted in. Messages are cleaned (names, register numbers, phones and emails removed), the noise is
dropped ("+1", "same", "anyone?", greetings), the rest is grouped by company and topic, and the
groups that many people talk about become one-line facts. The language model writes the facts when
it is available; otherwise each fact is a plain sentence built from the group.

Only drives you are in are kept for routine topics like attendance; everything runs on your laptop.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Iterable, Optional, Protocol

import requests

# ---------- reading chats ----------

ANDROID = re.compile(r"^(\d{1,2}/\d{1,2}/\d{2,4}),?\s+(\d{1,2}:\d{2}(?:\s?[ap]\.?m\.?)?)\s+-\s+([^:]{1,60}):\s?(.*)$", re.I)
IOS = re.compile(r"^\[(\d{1,2}/\d{1,2}/\d{2,4}),?\s+(\d{1,2}:\d{2}(?::\d{2})?(?:\s?[AP]M)?)\]\s+([^:]{1,60}):\s?(.*)$", re.I)


@dataclass
class Message:
    text: str
    source: str            # "whatsapp" | "haveloc chat" | "pasted"
    group: str = ""        # chat or group name (Haveloc groups are named after the drive)
    when: str = ""


def parse_whatsapp(text: str, group: str = "") -> list[Message]:
    """A WhatsApp 'Export chat' file (Android or iPhone format). Sender names are dropped."""
    out: list[Message] = []
    for line in text.replace("\u200e", "").splitlines():
        m = ANDROID.match(line) or IOS.match(line)
        if m:
            out.append(Message(m.group(4).strip(), "whatsapp", group, f"{m.group(1)} {m.group(2)}"))
        elif out and line.strip():
            out[-1].text += " " + line.strip()          # continuation of a multi-line message
    return out


def parse_plain(text: str, source: str = "pasted", group: str = "") -> list[Message]:
    """Copied chat text: one message per line ('12:30|text' and 'Name: text' are both fine)."""
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*\d{1,2}:\d{2}\s*\|?\s*", "", line).strip()
        if line.startswith("## "):
            group = line[3:].strip()
            continue
        if line:
            out.append(Message(line, source, group))
    return out


# ---------- cleaning ----------

SYSTEM = re.compile(r"(?i)<media omitted>|this message was deleted|joined using|left$|added|changed the (subject|group)"
                    r"|loading message|messages and calls are end-to-end|created group|security code")
NOISE = re.compile(r"(?i)^\W*(\+1|same|same here|me too|ok+|okay|k|yes|yeah|ya|yup|no|nope|hn|ji|hmm+|thanks?|thank you"
                   r"|ty|bro|guys|sir|hi|hello|good (morning|evening|night)|any update\W*|anyone\W*|update\W*|yeh"
                   r"|no use( ig)?|ig|right|true|done|ohh?|lol|haha+)\W*$")
EMOJI_ONLY = re.compile(r"^[\W\d_]*$")


def redact(text: str) -> str:
    t = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", text)
    t = re.sub(r"(\+91[\s-]?)?\b\d{10}\b", "[phone]", t)
    t = re.sub(r"(?i)\bRA\d{6,}\b", "[reg]", t)
    t = re.sub(r"(?i)\b(name|candidate)\s*[:\-–]\s*[^/\n|,]{1,60}", "", t)
    t = re.sub(r"(?i)\b(reg(istration)?\.?\s*(no|number)?|roll\s*(no|number))\s*[:.\-]?\s*\[reg\]", "", t)
    t = re.sub(r"(?i)\bI am [A-Z][\w.]*(\s+[A-Z][\w.]*){0,3}\s*(\([^)]*\))?,?\s*(?=I\b)", "", t)
    t = re.sub(r"(?i)\bI am [A-Z][\w.]*(\s+[A-Z][\w.]*){0,3}\s*(\([^)]*\))?,?", "I", t)
    t = re.sub(r"(?i)^(good (morning|evening|afternoon)\s*(sir|ma'?am)?\s*[,/]?\s*)", "", t)
    return re.sub(r"\s*/\s*/\s*|\s{2,}", " ", t).strip(" /,.-")


def is_noise(text: str) -> bool:
    return bool(SYSTEM.search(text) or NOISE.match(text) or EMOJI_ONLY.match(text) or len(text) < 8)


# ---------- grouping ----------

TOPICS = [
    ("attendance", r"attendance|rfid"),
    ("not_received", r"(didn'?t|did not|haven'?t|have not|not|never|yet to|still)\s+(yet\s+)?(receiv|reciev|recei|get|got)"
                     r"|did (anyone|any one|u|you) (get|receive|recieve)|anyone got .*(mail|link)"),
    ("technical_issue", r"technical (issue|error|glitch)|glitch|\berror\b|couldn'?t (write|attend|login|log in)|login issue"),
    ("retest", r"re-?test|reschedul|another (chance|opportunity)"),
    ("questions_asked", r"questions? (were|was) asked|coding questions|what (was|were) (in|asked)|behavio(u)?ral"),
    ("result", r"result|shortlist|selected|name list|offer letter"),
    ("form", r"google form|\bform\b"),
    ("deadline", r"deadline|last date|by \d|eod|extended"),
    ("next_step", r"when (will|can|do)|next round|interview (date|schedule)|technical assessment|assessment mail"),
]
INFO = re.compile(r"(?i)\b(check spam|spam folder|placement team said|old gmail|only for|is for|they can'?t|they are saying|they said|helpdesk|announced|came in|from reddit"
                  r"|confirmed|will begin|is applicable|no need to worry|received mine|i received|got (it|mine)"
                  r"|from hirevue|questions? (were|was)|\d+ (coding|behavio)|acceptance form|only the placement)\b")
STRONG = [r"no need to worry|placement team said", r"is applicable|announced|confirmed", r"they can'?t|they are saying|only the placement",
          r"only for", r"from reddit|from hirevue|received mine|i received"]


def _strength(m: str) -> int:
    return next((i for i, p in enumerate(STRONG) if re.search(p, m, re.I)), len(STRONG))


def topic_of(text: str) -> str:
    for name, pattern in TOPICS:
        if re.search(pattern, text, re.I):
            return name
    return "other"


def company_of(m: Message, companies: Iterable[str]) -> str:
    if m.group and m.source != "whatsapp":           # Haveloc groups (and "## " headers) name the drive
        head = re.split(r"\s+-\s+|\s+–\s+", m.group)[0].strip()
        if head and head.upper() != "SCOPE":
            return head
    low = m.text.lower()
    for c in sorted(companies, key=len, reverse=True):
        if c and re.search(rf"\b{re.escape(c.lower())}\b", low):
            return c
    for c in companies:                               # "Nimbus" for "Nimbus Cloud Systems"
        first = (c or "").split()[0].lower() if c else ""
        if len(first) >= 4 and re.search(rf"\b{re.escape(first)}\b", low):
            return c
    return ""


@dataclass
class Cluster:
    company: str
    topic: str
    messages: list[str] = field(default_factory=list)
    agree: int = 0               # "+1", "same", "me too" replies to these messages
    sources: set = field(default_factory=set)

    @property
    def count(self) -> int:
        return len(self.messages) + self.agree


def cluster(messages: list[Message], companies: Iterable[str], dropped: Optional[list] = None) -> list[Cluster]:
    dropped = dropped if dropped is not None else []
    groups: dict[tuple, Cluster] = {}
    last: Optional[Cluster] = None
    last_group, since_company = None, 0
    seen_text = set()
    for m in messages:
        raw = m.text.strip()
        if re.match(r"(?i)^\W*(\+1|same( here)?|me too|same issue)\W*$", raw) and last is not None:
            last.agree += 1
            continue
        if is_noise(raw):
            dropped.append(raw)
            continue
        text = redact(raw)
        if is_noise(text):
            dropped.append(raw)
            continue
        key_text = re.sub(r"\W+", " ", text.lower())[:80]
        company = company_of(m, companies)
        if not company and last is not None and last_group == (m.group, m.source) and since_company < 8:
            company = last.company                    # chats stay on one topic for a while
            since_company += 1
        else:
            since_company = 0
        key = (company, topic_of(text))
        c = groups.setdefault(key, Cluster(company, key[1]))
        if key_text in seen_text:                    # a copy-pasted template: counts, but stored once
            c.agree += 1
        else:
            seen_text.add(key_text)
            c.messages.append(text)
        c.sources.add(m.source)
        last, last_group = c, (m.group, m.source)
    return sorted(groups.values(), key=lambda c: c.count, reverse=True)


# ---------- turning groups into facts ----------

@dataclass
class Fact:
    text: str
    company: str
    topic: str
    count: int
    sources: list[str]


def best_reply(c: Cluster, pool: list[str], used: set) -> Optional[str]:
    """The most informative message about this company: an answer, not another question or complaint."""
    cands = [m for m in c.messages + [x for x in pool if x not in c.messages]
             if INFO.search(m) and not m.rstrip().endswith("?") and topic_of(m) != "not_received" and m not in used]
    cands.sort(key=lambda m: (_strength(m), m not in c.messages))
    if cands:
        used.add(cands[0])
    return cands[0] if cands else None


def _plain_fact(c: Cluster, pool: Optional[list[str]] = None, used: Optional[set] = None) -> str:
    who = f"{c.count} message{'s' if c.count != 1 else ''}"
    subject = c.company or "a drive"
    info = best_reply(c, pool or [], used if used is not None else set())
    lead = {
        "not_received": f"{subject}: many students say a mail or link hasn't arrived ({who}).",
        "technical_issue": f"{subject}: students report technical problems in the test ({who}).",
        "retest": f"{subject}: students are asking about a retest or reschedule ({who}).",
        "attendance": f"{subject}: attendance needs marking on Haveloc ({who}).",
        "questions_asked": f"{subject}: people are sharing what the test or interview asked ({who}).",
        "result": f"{subject}: talk about results and shortlists ({who}).",
        "form": f"{subject}: questions about a form ({who}).",
        "deadline": f"{subject}: a deadline is being discussed ({who}).",
        "next_step": f"{subject}: students are asking about the next round ({who}).",
    }.get(c.topic, f"{subject}: {who} about this.")
    return lead + (f" Useful reply: \"{info[:160]}\"" if info else "")


SUMMARY_SCHEMA = {"type": "object", "properties": {"fact": {"type": "string"}}, "required": ["fact"]}

SUMMARY_PROMPT = """Messages from a college placement chat about {company}, topic: {topic}. {count} messages.
Write ONE sentence (max 30 words) telling a student what is happening. Then, only if a message below says so,
add what was confirmed or what to do. Use ONLY facts stated in the messages; do not give your own advice.
Never include names. Return JSON {{"fact": "..."}}.

Messages:
{messages}"""


class Summarizer(Protocol):
    def summarize(self, prompt: str) -> dict: ...


class OllamaSummarizer:
    def __init__(self, model: str = "llama3.2", host: str = "http://localhost:11434", timeout: int = 120):
        self.model, self.host, self.timeout = model, host.rstrip("/"), timeout

    def summarize(self, prompt: str) -> dict:
        r = requests.post(f"{self.host}/api/chat", timeout=self.timeout, json={
            "model": self.model, "stream": False, "format": SUMMARY_SCHEMA, "options": {"temperature": 0},
            "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])


ROUTINE = {"attendance"}


def relevant(c: Cluster, my_drives: set[str]) -> bool:
    if not my_drives:
        return True
    mine = any(d and (d in c.company.lower() or c.company.lower() in d) for d in my_drives) if c.company else False
    if c.topic in ROUTINE:
        return mine                                   # attendance etc. only for drives you are in
    return mine or c.count >= 5                       # big topics from other drives still surface


def facts_from(clusters: list[Cluster], my_drives: Iterable[str] = (), summarizer: Optional[Summarizer] = None,
               limit: int = 6, min_count: int = 2) -> list[Fact]:
    drives = {d.lower() for d in my_drives if d}
    chosen = [c for c in clusters if c.count >= min_count and c.topic != "other" and relevant(c, drives)][:limit]
    pools: dict[str, list[str]] = defaultdict(list)
    for c in clusters:
        pools[c.company] += c.messages
    used: set = set()
    texts = {i: _plain_fact(c, pools[c.company], used) for i, c in enumerate(chosen)}
    for i, c in enumerate(chosen if summarizer else []):
        reply = best_reply(c, pools[c.company], set())
        msgs = c.messages[:10] + ([reply] if reply and reply not in c.messages[:10] else [])
        try:                                           # one group per call: the model can't mix them up
            fact = summarizer.summarize(SUMMARY_PROMPT.format(
                company=c.company or "a drive", topic=c.topic.replace("_", " "), count=c.count,
                messages="\n".join(f"- {m}" for m in msgs)[:1800])).get("fact")
            if fact:
                texts[i] = redact(str(fact))
        except Exception:
            pass                                       # model down: keep the plain sentence
    return [Fact(texts[i], c.company, c.topic, c.count, sorted(c.sources)) for i, c in enumerate(chosen)]


# ---------- the whole briefing ----------

def do_now(decisions: list[dict], my_drives: Iterable[str], now: datetime, hours: int = 72) -> list[dict]:
    """Deadlines in the next few days for steps you must take (follow-ups, events, applications)."""
    drives = {d.lower() for d in my_drives if d}
    out = []
    for d in decisions:
        if not d.get("apply_by") or d.get("verdict") == "skip":
            continue
        due = datetime.fromisoformat(d["apply_by"])
        if not (now <= due <= now + timedelta(hours=hours)):
            continue
        company = (d.get("company") or "").lower()
        if d.get("kind") in ("registration_step", "event") and drives and not any(x in company or company in x
                                                                                for x in drives if company):
            continue
        what = d.get("role") if d.get("kind") == "new_opportunity" and d.get("role") else d.get("title") or d.get("role")
        out.append({"company": d.get("company"), "what": what or "",
                    "kind": d.get("kind"), "due": d["apply_by"], "link": d.get("link")})
    return sorted(out, key=lambda x: x["due"])


def build(messages: list[Message], decisions: list[dict], my_drives: Iterable[str], now: datetime,
          summarizer: Optional[Summarizer] = None) -> dict:
    drives = list(my_drives)
    companies = {d.get("company") for d in decisions if d.get("company")} | set(drives)
    dropped: list = []
    clusters = cluster(messages, companies, dropped)
    facts = facts_from(clusters, drives, summarizer)
    return {"generated_at": now.isoformat(timespec="minutes"),
            "facts": [asdict(f) for f in facts],
            "do_now": do_now(decisions, drives, now),
            "stats": {"messages_read": len(messages), "noise_dropped": len(dropped),
                      "sources": dict(Counter(m.source for m in messages))}}
