"""Web dashboard: a small FastAPI app plus one HTML page.

Runs only on your own computer (127.0.0.1). Same agent, same rules, same
approval queue as the command line.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import approvals, pipeline
from .models import StudentProfile
from .rules import current_floor_lpa

PAGE = Path(__file__).parent / "static" / "index.html"


class RunRequest(BaseModel):
    source: str = "samples"          # "samples" or "gmail"
    days: int = 3


def create_app(profile: StudentProfile, policy: dict, out: Path, samples_dir: Path,
               use_llm: bool = True, model: str = "llama3.2") -> FastAPI:
    app = FastAPI(title="SRM Placement Agent")
    out.mkdir(parents=True, exist_ok=True)

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return PAGE.read_text()

    @app.get("/api/profile")
    def get_profile() -> dict:
        p = asdict(profile)
        p.pop("email", None)
        p["floor_lpa"] = current_floor_lpa(profile, policy)
        return p

    @app.get("/api/decisions")
    def get_decisions() -> list[dict]:
        store = out / "decisions.json"
        return json.loads(store.read_text()) if store.exists() else []

    @app.get("/api/pending")
    def get_pending() -> list[dict]:
        return approvals.load(out / "pending_approvals.json")

    @app.post("/api/run")
    def run(req: RunRequest) -> dict:
        try:
            if req.source == "gmail":
                notices_dir, files = pipeline.gmail_files(out, req.days)
            elif req.source == "samples":
                notices_dir, files = samples_dir, pipeline.notice_files(samples_dir)
            else:
                raise HTTPException(400, "source must be 'samples' or 'gmail'")
        except RuntimeError as e:
            raise HTTPException(400, str(e))
        result = pipeline.run(profile, policy, files, notices_dir, out, llm=pipeline.pick_llm(use_llm, model))
        return {"processed": len(result.decisions), "new_pending": result.new_pending}

    def _decide(action_id: str, approve: bool) -> dict:
        last = out / "last_notices_dir.txt"
        notices_dir = Path(last.read_text()) if last.exists() else samples_dir
        try:
            return approvals.decide(out / "pending_approvals.json", action_id, approve, profile, notices_dir, out,
                                    opener=lambda url: True)   # the browser page opens the form itself
        except KeyError as e:
            raise HTTPException(404, str(e))

    @app.post("/api/approve/{action_id}")
    def approve(action_id: str) -> dict:
        item = _decide(action_id, True)
        if item.get("kind") == "tailor_resume" and item.get("result"):
            item["notes"] = Path(item["result"]).read_text()
        return item

    @app.post("/api/reject/{action_id}")
    def reject(action_id: str) -> dict:
        return _decide(action_id, False)

    return app
