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
