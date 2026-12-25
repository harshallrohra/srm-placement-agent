"""Measure extraction accuracy against hand-labelled notices.

A labelled set is a folder with notices/<id>.txt and labels.json:
    {"<id>": {"kind": ..., "company": ..., "apply_by": "YYYY-MM-DD" | null,
              "ctc_lpa": float | null, "stipend": int | null,
              "batches": [int], "link": bool}}

    python -m spa.evaluate eval/real            # rules only
    python -m spa.evaluate eval/real --model llama3.2
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .extract_llm import LLMClient, OllamaClient, extract

FIELDS = ("kind", "company", "apply_by", "pay", "batches", "link")


def _norm(s: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def company_match(pred: Optional[str], truth: Optional[str]) -> bool:
    if truth is None:
        return True                      # nothing to find; extra company names are harmless
    p, t = _norm(pred), _norm(truth)
    return bool(p) and (p in t or t in p)


def predicted(n) -> dict:
    return {
        "kind": getattr(n, "kind", None),
        "company": n.company,
        "apply_by": n.apply_by.date().isoformat() if n.apply_by else None,
        "ctc_lpa": n.ctc_lpa,
        "stipend": n.stipend_per_month,
        "batches": sorted(n.eligibility.batches),
        "link": bool(getattr(n, "apply_url", None) or n.form_url),
    }


def compare(pred: dict, truth: dict) -> dict:
    pay_ok = (pred["ctc_lpa"] == truth.get("ctc_lpa")) and (pred["stipend"] == truth.get("stipend"))
    return {
        "kind": pred["kind"] == truth["kind"],
        "company": company_match(pred["company"], truth.get("company")),
        "apply_by": pred["apply_by"] == truth.get("apply_by"),
        "pay": pay_ok,
        "batches": pred["batches"] == sorted(truth.get("batches", [])),
        "link": pred["link"] == truth.get("link", False),
    }


@dataclass
class Report:
    total: int = 0
    correct: dict = field(default_factory=lambda: {f: 0 for f in FIELDS})
    deadline_found: int = 0          # truth has a deadline and we got the right date
    deadline_present: int = 0        # truth has a deadline
    wrong_dates: int = 0             # we gave a date that is wrong (worse than giving none)
    pay_found: int = 0               # truth states pay and we got it exactly
    pay_present: int = 0
    all_correct: int = 0
    misses: list = field(default_factory=list)

    def line(self, f: str) -> str:
        return f"{f:<9} {self.correct[f]:>3}/{self.total}  {100 * self.correct[f] / self.total:5.1f}%"

    def text(self) -> str:
        out = [f"{self.total} notices", *[self.line(f) for f in FIELDS],
               f"deadline recall   {self.deadline_found}/{self.deadline_present}",
               f"wrong dates given {self.wrong_dates}",
               f"pay recall        {self.pay_found}/{self.pay_present}",
               f"fully correct     {self.all_correct}/{self.total}"]
        return "\n".join(out)

    def as_dict(self) -> dict:
        return {"total": self.total, "correct": self.correct, "deadline_found": self.deadline_found,
                "deadline_present": self.deadline_present, "wrong_dates": self.wrong_dates,
                "pay_found": self.pay_found, "pay_present": self.pay_present,
                "all_correct": self.all_correct, "misses": self.misses}


def evaluate(folder: Path, client: Optional[LLMClient] = None, year: int = 2027, trust: str = "checked") -> Report:
    labels = json.loads((folder / "labels.json").read_text())
    rep = Report()
    for nid, truth in sorted(labels.items()):
        text = (folder / "notices" / f"{nid}.txt").read_text()
        pred = predicted(extract(nid, text, client, year, trust=trust))
        ok = compare(pred, truth)
        rep.total += 1
        for f in FIELDS:
            rep.correct[f] += ok[f]
        if truth.get("apply_by"):
            rep.deadline_present += 1
            rep.deadline_found += ok["apply_by"]
        if truth.get("ctc_lpa") is not None or truth.get("stipend") is not None:
            rep.pay_present += 1
            rep.pay_found += ok["pay"]
        if pred["apply_by"] and not ok["apply_by"]:
            rep.wrong_dates += 1
        if all(ok.values()):
            rep.all_correct += 1
        else:
            rep.misses.append({"id": nid, "wrong": [f for f in FIELDS if not ok[f]],
                               "pred": pred, "truth": truth})
    return rep


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="spa.evaluate")
    p.add_argument("folder", type=Path)
    p.add_argument("--model", help="Ollama model name; omit for rules only")
    p.add_argument("--trust", choices=["checked", "full"], default="checked",
                   help="full: use the model's answers as they come (AI mode)")
    p.add_argument("--show-misses", action="store_true")
    p.add_argument("--json", type=Path, help="write the full report here")
    a = p.parse_args(argv)
    client = None
    if a.model:
        client = OllamaClient(a.model)
        if not client.available():
            print("Ollama is not running; start it with `ollama serve`.")
            return 1
    rep = evaluate(a.folder, client, trust=a.trust)
    label = f"model ({a.model}, {a.trust} trust)" if a.model else "rules only"
    print(label + "\n" + rep.text())
    if a.show_misses:
        for m in rep.misses:
            print(f"- {m['id']}: {', '.join(m['wrong'])}")
            for f in m["wrong"]:
                key = {"pay": ("ctc_lpa", "stipend")}.get(f, (f,))
                for k in key:
                    print(f"    {k}: got {m['pred'].get(k)!r}, expected {m['truth'].get(k)!r}")
    if a.json:
        a.json.write_text(json.dumps(rep.as_dict(), indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
