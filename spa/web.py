"""Web dashboard: a small FastAPI app plus one HTML page.

Runs only on your own computer (127.0.0.1). Same agent, same rules, same
approval queue as the command line.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import approvals, briefing, haveloc, pipeline
from .feed import LiveFeed
from .models import StudentProfile
from .rules import current_floor_lpa

PAGE = Path(__file__).parent / "static" / "index.html"


class RunRequest(BaseModel):
    source: str = "samples"          # "samples" or "gmail"
    days: int = 3


class PasteRequest(BaseModel):
    text: str                        # one notice copied from Haveloc, mail or WhatsApp
    posted: str | None = None        # dd/mm/yyyy; defaults to today so 'Today 2 PM' resolves


class ChatUpload(BaseModel):
    name: str = "pasted"
    text: str


def create_app(profile: StudentProfile, policy: dict, out: Path, samples_dir: Path,
               use_llm: bool = True, model: str = "llama3.2", mode: str = "ai",
               browser_dir: Path | None = None, headless_browser: bool = False,
               form_runner=None, answerer=None, ai_briefing: bool = False) -> FastAPI:
    """mode="ai": the model reads, decides and fills forms (trusted fully). mode="checked": verified, rule-led.
    form_runner/answerer are injectable for tests; by default the real browser and the local model are used."""
    app = FastAPI(title="SRM Placement Agent")
    out.mkdir(parents=True, exist_ok=True)
    feed = LiveFeed(out / "feed.jsonl")
    browser_dir = browser_dir or Path.home() / ".spa" / "browser"
    busy = threading.Lock()

    def llm():
        return pipeline.pick_llm(use_llm, model)

    def run_pipeline(files, folder):
        client = llm()
        return pipeline.run(profile, policy, files, folder, out, llm=client, mode=mode,
                            decider=pipeline.pick_decider(client, model) if mode == "ai" else None)

    def my_drives() -> list[str]:
        drives, _ = haveloc.load(out)
        return list(profile.applied) + [re.split(r"\s+-\s+", d)[0] for d in drives]

    def chat_messages() -> list:
        msgs = []
        for f in sorted((out / "chats").glob("*.txt")) if (out / "chats").exists() else []:
            text = f.read_text(errors="ignore")
            parsed = briefing.parse_whatsapp(text, f.stem)
            msgs += parsed if parsed else briefing.parse_plain(text, "pasted", "")
        return msgs + haveloc.load(out)[1]

    def refresh_briefing() -> dict:
        store = out / "decisions.json"
        decisions = json.loads(store.read_text()) if store.exists() else []
        summarizer = None        # the grouped facts are clearer than what a 3B model writes; opt in with ai_briefing
        if ai_briefing and llm() is not None:
            summarizer = briefing.OllamaSummarizer(model=model)
        b = briefing.build(chat_messages(), decisions, my_drives(), datetime.now(), summarizer)
        (out / "briefing.json").write_text(json.dumps(b, indent=1))
        return b

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return PAGE.read_text()

    @app.get("/api/profile")
    def get_profile() -> dict:
        p = asdict(profile)
        p.pop("email", None)
        p["floor_lpa"] = current_floor_lpa(profile, policy)
        p["mode"] = mode
        p.pop("phone", None)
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
        result = run_pipeline(files, notices_dir)
        feed.add(f"{len(result.decisions)} notices processed")
        refresh_briefing()
        return {"processed": len(result.decisions), "new_pending": result.new_pending}

    @app.post("/api/paste")
    def paste(req: PasteRequest) -> dict:
        text = req.text.strip()
        if len(text) < 20:
            raise HTTPException(400, "paste the whole notice (title and text)")
        if len(text) > 20000:
            raise HTTPException(400, "that is longer than one notice")
        folder = out / "pasted"
        folder.mkdir(parents=True, exist_ok=True)
        if not re.search(r"(?im)^\s*posted\s*:", text):
            posted = req.posted or datetime.now().strftime("%d/%m/%Y")
            title, _, body = text.partition("\n")
            text = f"{title}\nPosted: {posted}\n{body}"
        path = folder / f"pasted_{datetime.now():%Y%m%d_%H%M%S_%f}.txt"
        path.write_text(text)
        result = run_pipeline([path], folder)
        d = result.decisions[0]
        feed.add(f"Read a pasted notice: {d.notice.company or 'unknown company'} → {d.recommendation or d.verdict.value}")
        refresh_briefing()
        return {"decision": pipeline.decision_to_dict(d), "new_pending": result.new_pending}

    # ---------- briefing ----------
    @app.get("/api/briefing")
    def get_briefing() -> dict:
        path = out / "briefing.json"
        return json.loads(path.read_text()) if path.exists() else refresh_briefing()

    @app.post("/api/briefing/refresh")
    def post_briefing() -> dict:
        return refresh_briefing()

    @app.post("/api/chats")
    def add_chat(req: ChatUpload) -> dict:
        if len(req.text) > 5_000_000:
            raise HTTPException(400, "that chat is too large; export a shorter period")
        folder = out / "chats"
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^\w.-]+", "_", req.name)[:60] or "pasted"
        (folder / f"{datetime.now():%Y%m%d_%H%M%S}_{name}").with_suffix(".txt").write_text(req.text)
        parsed = briefing.parse_whatsapp(req.text) or briefing.parse_plain(req.text)
        feed.add(f"Added {len(parsed)} chat messages from {name}")
        b = refresh_briefing()
        feed.add(f"Briefing ready: {len(b['facts'])} facts")
        return {"messages": len(parsed), "facts": len(b["facts"])}

    # ---------- live feed ----------
    @app.get("/api/feed")
    def get_feed(since: int = 0) -> list[dict]:
        return feed.read(since)

    # ---------- the agent fills a form ----------
    @app.post("/api/fill/{action_id}")
    def fill(action_id: str) -> dict:
        pending = approvals.load(out / "pending_approvals.json")
        item = next((i for i in pending if i["id"] == action_id), None)
        if item is None or item["kind"] != "fill_form":
            raise HTTPException(404, f"no form waiting with id {action_id}")
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "the agent is already filling a form")
        last = out / "last_notices_dir.txt"
        notices_dir = Path(last.read_text()) if last.exists() else samples_dir
        note = notices_dir / f"{item['notice_id']}.txt"
        about = note.read_text()[:2000] if note.exists() else item["summary"]

        def work():
            try:
                from .form_filler import OllamaAnswerer, run_form
                runner = form_runner or run_form
                ans = answerer if answerer is not None else (OllamaAnswerer(model=model) if llm() else None)
                res = runner(item["payload"]["url"], profile, about=about, answerer=ans, submit=True,
                             headless=headless_browser, user_data_dir=browser_dir, feed=feed.add,
                             screenshot_dir=out / "forms")
                log = out / "forms.json"
                hist = json.loads(log.read_text()) if log.exists() else []
                hist.append({"id": action_id, "url": item["payload"]["url"], "at": datetime.now().isoformat(),
                             **res.to_dict()})
                log.write_text(json.dumps(hist, indent=1))
                if res.status == "submitted":
                    approvals.decide(out / "pending_approvals.json", action_id, True, profile, notices_dir, out,
                                     opener=lambda url: True)
                elif res.status == "not_a_form":
                    import webbrowser
                    webbrowser.open(item["payload"]["url"])
                feed.add(f"Finished: {res.status}" + (f" ({res.message})" if res.message else ""))
            finally:
                busy.release()

        threading.Thread(target=work, daemon=True).start()
        feed.add(f"Starting: {item['summary']}")
        return {"started": True}

    # ---------- Haveloc sync ----------
    @app.post("/api/haveloc/sync")
    def sync() -> dict:
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "the agent is busy; try again in a moment")

        def work():
            try:
                feed.add("Opening Haveloc in your saved browser session…")
                drives, msgs = haveloc.read_chats(browser_dir, headless=headless_browser, feed=feed.add)
                haveloc.save(out, drives, msgs)
                notices = haveloc.read_notices(browser_dir, headless=headless_browser, feed=feed.add)
                folder = out / "haveloc_notices"
                folder.mkdir(parents=True, exist_ok=True)
                files = []
                for nid, text in notices:
                    f = folder / f"{nid}.txt"
                    f.write_text(text)
                    files.append(f)
                if files:
                    feed.add(f"The agent is reading {len(files)} notices…")
                    run_pipeline(files, folder)
                    feed.add(f"{len(files)} notices processed")
                b = refresh_briefing()
                feed.add(f"Briefing ready: {len(b['facts'])} facts from {b['stats']['messages_read']} messages")
            except haveloc.NeedsSignIn as e:
                feed.add(str(e))
            except Exception as e:                      # keep the server alive whatever happens
                feed.add(f"Haveloc sync failed: {e}")
            finally:
                busy.release()

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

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
