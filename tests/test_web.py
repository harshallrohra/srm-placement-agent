from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spa.models import Offer, StudentProfile
from spa.rules import DEFAULT_POLICY
from spa.web import create_app

SAMPLES = Path(__file__).parent.parent / "samples" / "notices"


@pytest.fixture
def client(tmp_path):
    profile = StudentProfile("Asha", "RA0", "a@example.com", 2027, "CSE", 8.4, 91, 72.5,
                             offers=[Offer("Small Co", 4.0)], skills=["python", "sql"])
    return TestClient(create_app(profile, DEFAULT_POLICY, tmp_path, SAMPLES, use_llm=False))


def test_page_loads(client):
    r = client.get("/")
    assert r.status_code == 200 and "SRM Placement Agent" in r.text


def test_profile_hides_email_and_shows_limit(client):
    p = client.get("/api/profile").json()
    assert "email" not in p and p["floor_lpa"] == 0 and p["cgpa"] == 8.4


def test_run_fills_board_and_queue(client):
    r = client.post("/api/run", json={"source": "samples"}).json()
    assert r["processed"] == 6 and r["new_pending"] >= 1
    verdicts = {d["company"]: d["verdict"] for d in client.get("/api/decisions").json()}
    assert verdicts["Kestrel Labs"] == "skip" and verdicts["Orbit Retail Tech"] == "ask_student"
    apply = [d for d in client.get("/api/decisions").json() if d["verdict"] == "apply"]
    assert all(d["gcal"].startswith("https://calendar.google.com/") for d in apply)


def test_approve_resume_returns_notes_and_reject_removes(client):
    client.post("/api/run", json={"source": "samples"})
    pending = client.get("/api/pending").json()
    resume = next(i for i in pending if i["kind"] == "tailor_resume")
    res = client.post(f"/api/approve/{resume['id']}").json()
    assert res["status"] == "approved" and "Resume notes" in res["notes"]
    form = next(i for i in client.get("/api/pending").json() if i["kind"] == "fill_form")
    assert client.post(f"/api/reject/{form['id']}").json()["status"] == "rejected"
    assert client.post(f"/api/reject/{form['id']}").status_code == 404


def test_gmail_without_settings_gives_clear_error(client, monkeypatch):
    monkeypatch.delenv("GMAIL_USER", raising=False)
    r = client.post("/api/run", json={"source": "gmail"})
    assert r.status_code == 400 and "GMAIL_USER" in r.json()["detail"]


def test_paste_a_notice(tmp_path):
    from fastapi.testclient import TestClient
    from spa.web import create_app
    from spa.models import StudentProfile
    profile = StudentProfile(name="T", register_no="R", email="t@x", batch=2027, branch="CSE",
                             cgpa=8.8, pct_10th=88, pct_12th=67)
    from spa.rules import DEFAULT_POLICY
    c = TestClient(create_app(profile, DEFAULT_POLICY, tmp_path / "out", tmp_path, use_llm=False))
    text = ("ACME - COMPANY REGISTRATION RQD\nYOU HAVE APPLIED AND ELIGIBLE FOR THE ACME COMPANY.\n"
            "LINK : https://example.com/acme\nDEADLINE TO REGISTER : 09:00 AM - 04.10.2099")
    r = c.post("/api/paste", json={"text": text, "posted": "01/10/2099"})
    assert r.status_code == 200
    d = r.json()["decision"]
    assert d["kind"] == "registration_step" and d["verdict"] == "apply" and d["company"] == "ACME"
    assert r.json()["new_pending"] == 1
    assert c.post("/api/paste", json={"text": "hi"}).status_code == 400
    assert any(x["notice_id"].startswith("pasted_") for x in c.get("/api/decisions").json())


def _app(tmp_path, **kw):
    from fastapi.testclient import TestClient
    from spa.models import StudentProfile
    from spa.rules import DEFAULT_POLICY
    from spa.web import create_app
    profile = StudentProfile(name="T", register_no="R", email="t@x", batch=2027, branch="CSE",
                             cgpa=8.8, pct_10th=88, pct_12th=67, applied=["Infosys"])
    return TestClient(create_app(profile, DEFAULT_POLICY, tmp_path / "out", tmp_path, use_llm=False, **kw))


def test_yes_fill_it_runs_the_agent_and_feed_shows_steps(tmp_path):
    import time
    from spa.form_filler import FormResult
    calls = []

    def fake_runner(url, profile, about, answerer, submit, headless, user_data_dir, feed, screenshot_dir):
        calls.append(url)
        feed("  NAME → T")
        return FormResult("submitted", title="ACME form", answers={"NAME": "T"})

    c = _app(tmp_path, form_runner=fake_runner)
    text = ("ACME - COMPANY REGISTRATION RQD\nYOU HAVE APPLIED AND ELIGIBLE FOR THE ACME COMPANY.\n"
            "LINK : https://forms.gle/acme\nDEADLINE TO REGISTER : 09:00 AM - 04.10.2099")
    d = c.post("/api/paste", json={"text": text, "posted": "01/10/2099"}).json()["decision"]
    assert d["fill_action"] and d["recommendation"]
    assert c.post(f"/api/fill/{d['fill_action']}").json() == {"started": True}
    for _ in range(50):
        msgs = [l["msg"] for l in c.get("/api/feed").json()]
        if any(m.startswith("Finished") for m in msgs):
            break
        time.sleep(0.1)
    assert calls == ["https://forms.gle/acme"]
    assert "Finished: submitted" in msgs and "  NAME → T" in msgs
    assert c.get("/api/pending").json() == []                    # done, so no longer waiting
    assert c.post("/api/fill/nope").status_code == 404


def test_chat_upload_builds_the_briefing(tmp_path):
    c = _app(tmp_path)
    export = ("12/12/26, 4:18 pm - A: I haven't received the Infosys mail\n"
              "12/12/26, 4:19 pm - B: Haven't received the Infosys mail either\n"
              "12/12/26, 4:20 pm - C: +1\n")
    r = c.post("/api/chats", json={"name": "WhatsApp Chat - Batch.txt", "text": export}).json()
    assert r["messages"] == 3 and r["facts"] >= 1
    b = c.get("/api/briefing").json()
    assert "Infosys" in b["facts"][0]["text"] and b["facts"][0]["sources"] == ["whatsapp"]
    assert c.get("/api/profile").json()["mode"] == "ai"
