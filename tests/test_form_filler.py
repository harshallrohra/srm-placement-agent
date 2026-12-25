"""The form filler against a local page built like a Google Form (no network, no real submission)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from spa.form_filler import Question, heuristic_answer, match_option, plan_answers, run_form
from spa.models import StudentProfile

PAGE = (Path(__file__).parent / "fixtures" / "mock_form.html").read_bytes()


def profile():
    return StudentProfile(name="Asha Kumar", register_no="RA2311000000001", email="asha@gmail.com",
                          batch=2027, branch="CSE", cgpa=8.4, pct_10th=91, pct_12th=72.5,
                          phone="9000000000", college_email="ak1234@srmist.edu.in")


@pytest.fixture
def server():
    got = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            self.wfile.write(PAGE)

        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200); self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/", got
    srv.shutdown()


class FakeModel:
    """Stands in for the language model: answers the one question rules can't."""
    def answer(self, questions, profile, about):
        return {q.index: "I enjoy robotics and embedded software." for q in questions if q.kind == "paragraph"}


def test_fills_and_submits_a_form(server, tmp_path):
    url, got = server
    feed = []
    r = run_form(url, profile(), answerer=FakeModel(), feed=feed.append, any_host=True)
    assert r.status == "submitted", r.message
    sent = got[0]
    assert sent["name"] == "Asha Kumar" and sent["reg"] == "RA2311000000001"
    assert sent["mail"] == "ak1234@srmist.edu.in" and sent["phone"] == "9000000000"
    assert sent["interest"] == "Yes" and sent["branch"] == "CSE" and sent["cgpa"] == "8.4"
    assert sent["why"].startswith("I enjoy")
    assert any("recorded" in line for line in feed)


def test_practice_run_does_not_submit(server):
    url, got = server
    r = run_form(url, profile(), answerer=FakeModel(), submit=False, feed=lambda s: None, any_host=True)
    assert r.status == "filled" and got == []


def test_unanswerable_required_question_stops_before_submit(server):
    url, got = server
    r = run_form(url, profile(), answerer=None, feed=lambda s: None, any_host=True)
    assert r.status == "missing_answers" and "Why do you want" in r.message and got == []


def test_non_google_link_is_not_filled(server):
    url, _ = server
    assert run_form(url, profile(), feed=lambda s: None).status == "not_a_form"


@pytest.mark.parametrize("title,kind,options,expected", [
    ("NAME", "text", [], "Asha Kumar"),
    ("REGISTER NUMBER", "text", [], "RA2311000000001"),
    ("COLLEGE MAIL ID", "text", [], "ak1234@srmist.edu.in"),
    ("Personal Email", "text", [], "asha@gmail.com"),
    ("WhatsApp number", "text", [], "9000000000"),
    ("Year of passing", "text", [], "2027"),
    ("Are you willing to relocate?", "radio", ["Yes", "No"], "Yes"),
    ("Which date are you available?", "radio", ["- 20th December", "- 21st December"], "- 20th December"),
    ("If you are not interested, mention the reason", "text", [], "NA"),
    ("Favourite colour", "text", [], None),
])
def test_heuristic_answers(title, kind, options, expected):
    assert heuristic_answer(Question(0, title, kind, options), profile()) == expected


def test_model_answer_is_snapped_to_a_real_option():
    assert match_option("yes", ["Yes", "No"]) == "Yes"
    assert match_option("Maybe", ["Yes", "No"]) is None
    qs = [Question(0, "Pick one", "radio", ["Yes", "No"])]

    class M:
        def answer(self, q, p, a):
            return {0: "yes"}
    assert plan_answers(qs, profile(), "", M()) == {0: "Yes"}
