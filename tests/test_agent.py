from datetime import datetime
from pathlib import Path

import pytest

from spa.agent import Agent, decide
from spa.extract_llm import extract
from spa.extract_rules import extract_with_rules, parse_lpa, parse_stipend
from spa.models import Offer, StudentProfile, Verdict
from spa.rules import DEFAULT_POLICY, current_floor_lpa, policy_effects

SAMPLES = Path(__file__).parent.parent / "samples" / "notices"
NOW = datetime(2026, 12, 24, 12, 0)


@pytest.fixture
def student():
    return StudentProfile(name="Test", register_no="RA0", email="t@example.com", batch=2027,
                          branch="CSE", cgpa=8.4, pct_10th=91, pct_12th=72.5)


def read(name):
    return (SAMPLES / name).read_text()


# --- extraction -------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("CTC: 6.5 LPA", 6.5),
    ("Package - Rs. 12,10,000 per annum", 12.1),
    ("CTC ₹9.1 - 9.6 LPA", 9.1),
    ("no pay here", None),
])
def test_parse_lpa(text, expected):
    assert parse_lpa(text) == expected


def test_parse_stipend_k_suffix():
    assert parse_stipend("stipend 30K") == 30000
    assert parse_stipend("Stipend: 40,000 per month") == 40000


def test_full_notice():
    n = extract_with_rules("n1", read("01_nimbus_sde.txt"))
    assert n.company == "Nimbus Cloud Systems"
    assert n.ctc_lpa == 14 and n.stipend_per_month == 40000
    assert n.apply_by == datetime(2026, 12, 28, 10, 0)
    assert n.eligibility.min_cgpa == 7.5 and n.eligibility.batches == [2027]
    assert n.eligibility.min_10th_pct == 70 and n.eligibility.min_12th_pct == 70
    assert n.eligibility.backlogs_allowed is False
    assert n.form_url.startswith("https://forms.gle/")
    assert not n.missing_fields


def test_vague_notice_lists_what_is_missing():
    n = extract_with_rules("n5", read("05_mystery.txt"))
    assert {"company", "apply_by", "pay"} <= set(n.missing_fields)


# --- model cross-check ------------------------------------------------------

class FakeLLM:
    def __init__(self, answer):
        self.answer = answer

    def extract(self, text, year):
        return self.answer


def test_invented_number_from_model_is_rejected():
    text = read("04_kestrel_ml.txt")
    fake = FakeLLM({"company": "Kestrel Labs", "role": "ML Engineer Intern", "job_type": "intern_to_full_time",
                    "ctc_lpa": 25.0, "min_cgpa": 8.5})          # 25 LPA is not in the notice
    n = extract("k", text, fake)
    assert n.ctc_lpa == 9.6


def test_model_failure_falls_back_to_rules():
    class Broken:
        def extract(self, text, year):
            raise ConnectionError("ollama down")
    n = extract("k", read("04_kestrel_ml.txt"), Broken())
    assert n.company == "Kestrel Labs"


# --- rules and policy -------------------------------------------------------

def test_cgpa_below_cutoff_is_skipped(student):
    d = decide(extract_with_rules("k", read("04_kestrel_ml.txt")), student, DEFAULT_POLICY, NOW)
    assert d.verdict is Verdict.SKIP and "CGPA" in d.reasons[0]


def test_wrong_batch_is_skipped(student):
    d = decide(extract_with_rules("v", read("03_vertex_analytics.txt")), student, DEFAULT_POLICY, NOW)
    assert d.verdict is Verdict.SKIP and "batch" in d.reasons[0]


def test_non_tech_role_needs_the_students_call(student):
    d = decide(extract_with_rules("o", read("02_orbit_sales.txt")), student, DEFAULT_POLICY, NOW)
    assert d.verdict is Verdict.ASK_STUDENT
    assert any("non-tech" in w for w in d.warnings)


def test_missing_details_ask_instead_of_guessing(student):
    d = decide(extract_with_rules("m", read("05_mystery.txt")), student, DEFAULT_POLICY, NOW)
    assert d.verdict is Verdict.ASK_STUDENT and not any(a.kind == "fill_form" for a in d.actions)


def test_deadline_passed_is_skipped(student):
    late = datetime(2027, 1, 2)
    d = decide(extract_with_rules("n", read("01_nimbus_sde.txt")), student, DEFAULT_POLICY, late)
    assert d.verdict is Verdict.SKIP and "deadline passed" in d.reasons[0]


def test_two_x_rule_blocks_lower_paying_drives(student):
    student.offers = [Offer("Acme", 6.0)]
    assert current_floor_lpa(student, DEFAULT_POLICY) == 12.0
    n = extract_with_rules("k", read("04_kestrel_ml.txt"))       # 9.6 LPA
    blockers, _ = policy_effects(n, student, DEFAULT_POLICY)
    assert blockers and "12" in blockers[0]


def test_offer_below_5_lpa_does_not_trigger_two_x(student):
    student.offers = [Offer("Small Co", 4.5)]
    assert current_floor_lpa(student, DEFAULT_POLICY) == 0


def test_mass_recruiter_exception(student):
    student.offers = [Offer("Infosys", 6.5, is_mass_recruiter=True)]
    assert current_floor_lpa(student, DEFAULT_POLICY) == 10.0


# --- agent actions and approvals --------------------------------------------

def test_agent_runs_safe_actions_and_queues_risky_ones(student, tmp_path):
    ran = []
    agent = Agent(student, DEFAULT_POLICY, tmp_path, clock=lambda: NOW,
                  executors={"calendar_event": lambda a, d: ran.append(a.summary)})
    d = agent.handle("01_nimbus_sde", read("01_nimbus_sde.txt"))
    assert d.verdict is Verdict.APPLY
    assert len(ran) == 2                                         # deadline + campus visit
    risky = [a for a in d.actions if a.requires_approval]
    assert risky and all(a.status == "waiting_approval" for a in risky)
    assert (tmp_path / "audit.jsonl").read_text().count("\n") >= 4


def test_dry_run_takes_no_actions(student, tmp_path):
    ran = []
    agent = Agent(student, DEFAULT_POLICY, tmp_path, dry_run=True, clock=lambda: NOW,
                  executors={"calendar_event": lambda a, d: ran.append(1)})
    agent.handle("01_nimbus_sde", read("01_nimbus_sde.txt"))
    assert ran == []


def test_failed_action_does_not_stop_the_run(student, tmp_path):
    def boom(a, d):
        raise OSError("disk full")
    agent = Agent(student, DEFAULT_POLICY, tmp_path, clock=lambda: NOW, executors={"calendar_event": boom})
    d = agent.handle("01_nimbus_sde", read("01_nimbus_sde.txt"))
    assert any(a.status == "failed" for a in d.actions)
    assert any(a.kind == "reminder" and a.status == "done" for a in d.actions)


def test_model_silence_does_not_erase_values_found_by_rules():
    # the model left pay and CGPA empty; the notice states them
    fake = FakeLLM({"company": "Nimbus Cloud Systems", "role": "SDE Intern", "job_type": "intern_to_full_time",
                    "ctc_lpa": None, "stipend_per_month": None, "min_cgpa": None})
    n = extract("n", read("01_nimbus_sde.txt"), fake)
    assert n.ctc_lpa == 14 and n.stipend_per_month == 40000 and n.eligibility.min_cgpa == 7.5


def test_branch_invented_by_model_is_ignored(student):
    fake = FakeLLM({"company": "Infosys", "role": "Systems Engineer", "job_type": "full_time",
                    "branches": ["ENGINEERING"]})              # 'engineering' is not a branch in the notice
    n = extract("i", read("06_infosys.txt"), fake)
    assert n.eligibility.branches == []
    assert decide(n, student, DEFAULT_POLICY, NOW).verdict is Verdict.APPLY
