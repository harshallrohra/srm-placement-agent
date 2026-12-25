"""Formats seen on the real SRM Haveloc notice board, and the agent's handling of each notice type."""
from datetime import date, datetime
from pathlib import Path

import pytest

from spa.agent import decide
from spa.evaluate import evaluate
from spa.extract_llm import extract
from spa.extract_rules import (classify, company_from_title, extract_with_rules, parse_deadline,
                               parse_eligibility, parse_lpa, parse_stipend)
from spa.models import StudentProfile, Verdict

ROOT = Path(__file__).resolve().parent.parent
POSTED = date(2026, 10, 3)


@pytest.mark.parametrize("line,expected", [
    ("DEADLINE TO REGISTER : 09:00 AM - 04.10.2026", datetime(2026, 10, 4, 9, 0)),
    ("Deadline for Submission: 02:00 PM, 05 November 2026", datetime(2026, 11, 5, 14, 0)),
    ("Deadline: 11:59 P.M., 20-08-2026", datetime(2026, 8, 20, 23, 59)),
    ("Application Deadline: 30th December 2026", datetime(2026, 12, 30, 23, 59)),
    ("Registrations continue until Oct 30th, 2026.", datetime(2026, 10, 30, 23, 59)),
    ("Deadline: Today, 2:00 PM", datetime(2026, 10, 3, 14, 0)),
    ("NOTE: REGISTRATION CLOSES BY 2 PM TODAY", datetime(2026, 10, 3, 14, 0)),
    ("Application Window: 19 November – 30 November 2026", datetime(2026, 11, 30, 23, 59)),
])
def test_real_deadline_formats(line, expected):
    assert parse_deadline(line, 2026, POSTED) == expected


def test_odd_time_does_not_crash():
    # found on a held-out notice: '6 30 pm' used to raise "hour must be in 0..23"
    assert parse_deadline("Deadline: 11.09.2026, 6 30 pm", 2026, POSTED) == datetime(2026, 9, 11, 23, 59)


def test_today_without_posted_date_is_not_guessed():
    assert parse_deadline("Deadline: Today 6 PM", 2026, None) is None


@pytest.mark.parametrize("text,expected", [
    ("Stipend: INR 75,000 per month", 75000),
    ("Stipend : 30,000", 30000),
    ("₹40,000 per month stipend + PPO opportunity", 40000),
    ("Stipend will be provided.", None),
])
def test_stipend_formats(text, expected):
    assert parse_stipend(text) == expected


def test_monthly_salary_becomes_lpa():
    assert parse_lpa("Salary : Rs.60000 to Rs.1,80,000 Per Month") == 7.2


@pytest.mark.parametrize("text,expected", [
    ("Students only – 2027/2028/2029 Batch ONLY", [2027, 2028, 2029]),
    ("Pre-final and final year students (2027 & 2028 pass-outs)", [2027, 2028]),
    ("Final-year engineering students graduating in 2027", [2027]),
    ("TATA Group is hiring 2027 graduates", [2027]),
])
def test_batch_formats(text, expected):
    assert parse_eligibility(text).batches == expected


@pytest.mark.parametrize("title,expected", [
    ("RELIANCE INDUSTRIES - COMPANY REGISTRATION RQD - DEADLINE 04.10.2026", "RELIANCE INDUSTRIES"),
    ("Comviva | mandatory company registration | Deadline : Today 2 PM |", "Comviva"),
    ("Job application update for Data Migration Engineer Intern at Q2 Software", "Q2 Software"),
    ("NOTICE TO STUDENTS – UPCOMING DECEMBER RECRUITMENT DRIVES", None),
])
def test_company_from_title(title, expected):
    assert company_from_title(title, "") == expected


@pytest.mark.parametrize("title,body,kind", [
    ("ACME - COMPANY REGISTRATION RQD", "YOU HAVE APPLIED AND ELIGIBLE FOR THE ACME COMPANY.", "registration_step"),
    ("Quasar Hackathon 2026", "Prize pool of ₹2 Lakhs.", "competition"),
    ("Nova | Pre Placement Talk ( PPT )", "Attendance is mandatory.", "event"),
    ("Orion – Update", "Orion has cancelled the role for CSE/IT students.", "general"),
    ("Lumen is hiring interns", "Stipend: 45,000 per month", "new_opportunity"),
])
def test_classify(title, body, kind):
    assert classify(title, body, has_pay="Stipend" in body) == kind


def _student():
    return StudentProfile(name="T", register_no="R", email="t@x", batch=2027, branch="CSE",
                          cgpa=8.8, pct_10th=88, pct_12th=67)


def _notice(text):
    return extract_with_rules("n", text, 2026)


def test_registration_step_is_urgent_and_link_needs_approval():
    n = _notice("ACME - COMPANY REGISTRATION RQD\nPosted: 01/10/2026\n\nYOU HAVE APPLIED AND ELIGIBLE FOR THE ACME"
                " COMPANY.\nLINK : https://example.com/acme\nDEADLINE TO REGISTER : 09:00 AM - 04.10.2026")
    d = decide(n, _student(), {}, datetime(2026, 10, 1, 12))
    assert d.verdict is Verdict.APPLY
    kinds = {a.kind: a for a in d.actions}
    assert kinds["fill_form"].requires_approval and kinds["fill_form"].payload["url"] == "https://example.com/acme"
    assert "reminder" in kinds and "calendar_event" in kinds


def test_general_notice_is_skipped_and_competition_is_optional():
    gen = _notice("Orion – Update\nPosted: 19/09/2026\n\nOrion has cancelled the role for CSE/IT students.")
    comp = _notice("Quasar Hackathon\nPosted: 05/09/2026\n\nPrize pool of ₹2 Lakhs.\nRegistrations close on 25 September 2026.")
    now = datetime(2026, 9, 6)
    assert decide(gen, _student(), {}, now).verdict is Verdict.SKIP
    dc = decide(comp, _student(), {}, now)
    assert dc.verdict is Verdict.ASK_STUDENT and any(a.kind == "reminder" for a in dc.actions)


def test_portal_post_without_pay_is_not_blocked_as_missing_fields():
    n = _notice("Nova | Pre Placement Talk ( PPT )\nPosted: 03/09/2026\n\nAttend today at 4 PM.")
    assert n.kind == "event" and n.missing_fields == []


class KindModel:
    def __init__(self, answer):
        self.answer = answer

    def extract(self, text, year):
        return self.answer


def test_model_kind_used_for_portal_posts_but_invented_company_rejected():
    text = "Virtusa Jatayu Season 6 | Registrations Are Now Open!\nPosted: 15/09/2026\n\nTeams of 3 to 5."
    n = extract("v", text, KindModel({"kind": "competition", "company": "Infosys", "role": None,
                                      "job_type": "unknown"}), 2026)
    assert n.kind == "competition"
    assert n.company == "Virtusa Jatayu Season 6"      # rules value: 'Infosys' is not in the text


def test_evaluator_on_public_sample():
    rep = evaluate(ROOT / "eval" / "sample")
    assert rep.total == 5 and rep.all_correct == 5 and rep.wrong_dates == 0


@pytest.mark.parametrize("line,expected", [
    ("The deadline has been extended until 30th August, EOD.", datetime(2026, 8, 30, 23, 59)),
    ("The registration link has been extended until today, 10:00 PM.", datetime(2026, 10, 3, 22, 0)),
    ("Please verify your details once again before tomorrow at 9:00 AM.", datetime(2026, 10, 4, 9, 0)),
    ("COMPLETE THE REGISTRATION PROCESS BEFORE EOD TODAY.", datetime(2026, 10, 3, 23, 59)),
    ("Registrations might close by 25th September.", datetime(2026, 9, 25, 23, 59)),
    ("Join 5 minutes before the scheduled time.", None),
])
def test_more_deadline_phrasings(line, expected):
    assert parse_deadline(line, 2026, POSTED) == expected


def test_prize_money_is_not_read_as_pay():
    text = ("Smart HMI Innovation Marathon\nPosted: 20/08/2026\n\nWINNING TEAM: CASH PRIZE OF ₹2.25 LAKHS "
            "(₹40,000 PER MEMBER).\nTop teams may get an internship.\nLINK : https://example.com/f")
    n = extract("s", text, KindModel({"kind": "new_opportunity", "company": "Smart HMI", "role": None,
                                      "job_type": "intern", "ctc_lpa": 2.25, "stipend_per_month": 40000}), 2026)
    assert n.ctc_lpa is None and n.stipend_per_month is None
    assert n.kind == "competition"          # contest words, no pay: the rules' type stands


def test_real_stipend_from_model_is_kept():
    text = "Lumen is hiring interns\nPosted: 12/11/2026\n\nStipend: INR 45,000 per month\nApply: https://example.com"
    n = extract("l", text, KindModel({"kind": "new_opportunity", "company": "Lumen", "role": "Intern",
                                      "job_type": "intern", "stipend_per_month": 45000}), 2026)
    assert n.stipend_per_month == 45000 and n.kind == "new_opportunity"
