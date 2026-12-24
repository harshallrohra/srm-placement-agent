import json
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from spa import approvals
from spa.cli import main
from spa.gmail_source import body_text, fetch_notices, html_to_text, is_placement_mail
from spa.models import StudentProfile
from spa.notify import gcal_link, send_telegram, split_message

SAMPLES = Path(__file__).parent.parent / "samples" / "notices"


def make_mail(subject, sender, body, html=False, mid="<1@x>"):
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["Message-ID"] = subject, sender, mid
    msg.attach(MIMEText(body, "html" if html else "plain"))
    return msg.as_bytes()


class FakeIMAP:
    def __init__(self, mails):
        self.mails, self.readonly = mails, None

    def login(self, user, pw):
        self.user = user

    def select(self, box, readonly=False):
        self.readonly = readonly

    def search(self, charset, criteria):
        return "OK", [b" ".join(str(i + 1).encode() for i in range(len(self.mails)))]

    def fetch(self, num, what):
        return "OK", [(b"1", self.mails[int(num) - 1])]

    def logout(self):
        pass


# --- Gmail -----------------------------------------------------------------

def test_html_mail_becomes_text():
    assert "Apply by: 28 Dec" in html_to_text("<p>Company: X</p><p>Apply by: 28 Dec</p>")


def test_filter_by_sender_or_subject():
    assert is_placement_mail("cdc@srmist.edu.in", "hello", ["srmist.edu.in"], [])
    assert is_placement_mail("x@y.com", "Campus Placement Drive", [], ["placement"])
    assert not is_placement_mail("deals@shop.com", "50% off", ["srmist.edu.in"], ["placement"])


def test_fetch_saves_only_new_placement_mails(tmp_path):
    fake = FakeIMAP([
        make_mail("Placement drive: Acme", "careers@srmist.edu.in", "Company: Acme\nRole: SDE", mid="<a>"),
        make_mail("Weekend sale", "shop@example.com", "buy now", mid="<b>"),
        make_mail("Hiring – Beta", "x@y.com", "<p>Company: Beta</p>", html=True, mid="<c>"),
    ])
    state = tmp_path / "seen.json"
    files = fetch_notices("u", "p", tmp_path / "inbox", state, senders=["srmist.edu.in"], imap_factory=lambda: fake)
    assert len(files) == 2 and fake.readonly is True
    assert "Company: Acme" in files[0].read_text()
    again = fetch_notices("u", "p", tmp_path / "inbox", state, senders=["srmist.edu.in"], imap_factory=lambda: fake)
    assert again == []                                            # each mail processed once


# --- notify ----------------------------------------------------------------

def test_gcal_link_has_event_details():
    link = gcal_link("Apply: Acme", datetime(2026, 12, 28, 8, 0), 120)
    assert "action=TEMPLATE" in link and "20261228T080000%2F20261228T100000" in link


def test_long_summary_is_split_for_telegram():
    text = "line\n" * 2000
    chunks = split_message(text, limit=4000)
    assert all(len(c) <= 4000 for c in chunks) and "".join(chunks) == text


def test_send_telegram_posts_each_chunk():
    calls = []

    class FakeResp:
        def raise_for_status(self):
            pass

    class FakeSession:
        def post(self, url, json, timeout):
            calls.append((url, json))
            return FakeResp()

    assert send_telegram("TOKEN", "42", "hello", session=FakeSession()) == 1
    assert calls[0][0].endswith("/botTOKEN/sendMessage") and calls[0][1]["chat_id"] == "42"


# --- approvals ---------------------------------------------------------------

def test_resume_notes_never_claim_missing_skills():
    p = StudentProfile("A", "R", "e", 2027, "CSE", 8.8, 90, 70, skills=["Python", "SQL", "Docker"])
    notes = approvals.resume_notes("We need Python, Java and Docker experience.", p)
    first, gap = notes.split("Asked for but not")
    assert "python" in first and "docker" in first
    assert "java" in gap and "java" not in first


def test_cli_end_to_end_with_approval(tmp_path, capsys):
    profile = tmp_path / "p.yaml"
    profile.write_text("name: A\nregister_no: R\nemail: e\nbatch: 2027\nbranch: CSE\ncgpa: 8.8\n"
                       "pct_10th: 90\npct_12th: 75\nskills: [python, docker]\n")
    out = tmp_path / "out"
    main(["--out", str(out), "run", "--notices", str(SAMPLES), "--profile", str(profile),
          "--no-llm", "--now", "2026-12-24T12:00"])
    pending = json.loads((out / "pending_approvals.json").read_text())
    resume = next(i for i in pending if i["kind"] == "tailor_resume")
    main(["--out", str(out), "approve", resume["id"], "--profile", str(profile)])
    assert (out / "resume_notes" / f"{resume['notice_id']}.md").exists()
    assert resume["id"] not in {i["id"] for i in json.loads((out / "pending_approvals.json").read_text())}
    form = next(i for i in pending if i["kind"] == "fill_form")
    main(["--out", str(out), "reject", form["id"]])
    assert "rejected" in capsys.readouterr().out
