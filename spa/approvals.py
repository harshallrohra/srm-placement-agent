"""The approval queue: list, approve or reject actions the agent will not take on its own.

Approved actions run here:
- tailor_resume -> writes resume notes: which skills the job asks for that you have,
                   and which it asks for that you don't (so you never claim a skill falsely)
- fill_form     -> opens the registration form in your browser for you to check and submit
"""
from __future__ import annotations

import json
import re
import webbrowser
from pathlib import Path
from typing import Callable, Optional

from .models import StudentProfile

COMMON_SKILLS = ["python", "java", "c++", "c", "javascript", "typescript", "sql", "mysql", "postgresql",
                 "mongodb", "react", "node", "fastapi", "django", "flask", "docker", "kubernetes", "aws",
                 "azure", "gcp", "linux", "git", "networking", "tcp/ip", "machine learning", "deep learning",
                 "pandas", "numpy", "scikit-learn", "tensorflow", "pytorch", "data structures", "algorithms",
                 "dbms", "operating systems", "rest", "api", "ci/cd", "excel", "power bi", "tableau"]


def load(path: Path) -> list[dict]:
    return json.loads(path.read_text()) if path.exists() else []


def save(path: Path, items: list[dict]) -> None:
    path.write_text(json.dumps(items, indent=2))


def skills_in(text: str) -> set[str]:
    t = f" {text.lower()} "
    found = set()
    for s in COMMON_SKILLS:
        pat = rf"(?<![a-z0-9+]){re.escape(s)}(?![a-z0-9+])"
        if re.search(pat, t):
            found.add(s)
    return found


def resume_notes(notice_text: str, profile: StudentProfile) -> str:
    wanted = skills_in(notice_text)
    have = {s.lower() for s in profile.skills}
    match, gap = sorted(wanted & have), sorted(wanted - have)
    lines = ["Resume notes", "", "Put these first (the job asks for them and you have them):"]
    lines += [f"- {s}" for s in match] or ["- (none of the listed skills matched; lead with your strongest project)"]
    lines += ["", "Asked for but not on your profile (do not claim; learn or skip):"]
    lines += [f"- {s}" for s in gap] or ["- none"]
    return "\n".join(lines) + "\n"


def decide(pending_path: Path, action_id: str, approve: bool, profile: StudentProfile,
           notices_dir: Path, out_dir: Path, opener: Optional[Callable[[str], bool]] = None) -> dict:
    items = load(pending_path)
    item = next((i for i in items if i["id"] == action_id), None)
    if item is None:
        raise KeyError(f"no pending action with id {action_id}")
    items.remove(item)
    save(pending_path, items)
    if not approve:
        item["status"] = "rejected"
        return item
    if item["kind"] == "tailor_resume":
        src = next((p for p in notices_dir.iterdir() if p.stem == item["notice_id"]), None)
        text = src.read_text(errors="ignore") if src else ""
        out = out_dir / "resume_notes" / f"{item['notice_id']}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(resume_notes(text, profile))
        item["result"] = str(out)
    elif item["kind"] == "fill_form":
        (opener or webbrowser.open)(item["payload"]["url"])
        item["result"] = "form opened in your browser; check the answers and submit it yourself"
    item["status"] = "approved"
    return item
