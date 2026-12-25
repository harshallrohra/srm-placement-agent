"""AI mode: the model's reading is trusted fully and the model makes the call."""
from datetime import datetime

from spa.agent import Agent
from spa.ai_decide import build_prompt, decide_with_ai, two_x_effect
from spa.extract_llm import extract
from spa.extract_rules import extract_with_rules
from spa.models import Offer, StudentProfile, Verdict
from spa.rules import DEFAULT_POLICY

NOTICE = ("Lumen Labs is hiring – SDE (2027 Batch)\nPosted: 20/12/2026\n\nCTC: 6 LPA\nApply: https://forms.gle/abc\n"
          "Last Date to Apply: 30th December 2026")


def student(**kw):
    base = dict(name="T", register_no="R", email="t@x", batch=2027, branch="CSE", cgpa=8.8, pct_10th=88, pct_12th=67)
    base.update(kw)
    return StudentProfile(**base)


class Model:
    def __init__(self, answer):
        self.answer = answer

    def extract(self, text, year):
        return self.answer


def test_full_trust_takes_the_models_values_even_without_textual_proof():
    m = {"kind": "new_opportunity", "company": "Lumen", "role": "SDE", "job_type": "full_time", "ctc_lpa": 7.0}
    assert extract("n", NOTICE, Model(m), 2026, trust="full").ctc_lpa == 7.0       # 7 is not in the text
    assert extract("n", NOTICE, Model(m), 2026, trust="checked").ctc_lpa == 6.0    # checked mode keeps the text's 6


def test_two_x_effect_text():
    n = extract_with_rules("n", NOTICE, 2026)
    assert "at least 12 LPA" in two_x_effect(n, DEFAULT_POLICY)


class Decider:
    def __init__(self, out):
        self.out, self.prompts = out, []

    def decide(self, prompt):
        self.prompts.append(prompt)
        return self.out


def test_ai_decides_and_offers_to_fill():
    n = extract_with_rules("n", NOTICE, 2026)
    dec = Decider({"verdict": "ask_student", "recommendation": "Your call: 6 LPA would lock you to 12 LPA+ drives.",
                   "reasons": ["eligible", "low pay for your CGPA"], "confidence": 0.7})
    d = decide_with_ai(n, student(), DEFAULT_POLICY, datetime(2026, 12, 21), dec)
    assert d.decided_by == "ai" and d.verdict is Verdict.ASK_STUDENT
    assert d.recommendation.startswith("Your call")
    assert any(a.kind == "fill_form" and a.requires_approval for a in d.actions)
    assert "12 LPA" in dec.prompts[0] and "8.8" in dec.prompts[0]


def test_ai_skip_has_no_fill_and_model_failure_falls_back():
    n = extract_with_rules("n", NOTICE, 2026)
    d = decide_with_ai(n, student(), DEFAULT_POLICY, datetime(2026, 12, 21),
                       Decider({"verdict": "skip", "recommendation": "Skip it: x", "reasons": []}))
    assert not any(a.kind == "fill_form" for a in d.actions)

    class Broken:
        def decide(self, prompt):
            raise RuntimeError("down")
    d2 = decide_with_ai(n, student(), DEFAULT_POLICY, datetime(2026, 12, 21), Broken())
    assert d2.decided_by == "rules" and d2.recommendation


def test_prompt_mentions_existing_offer_floor():
    s = student(offers=[Offer("Acme", 6.0)])
    assert "12 LPA" in build_prompt(extract_with_rules("n", NOTICE, 2026), s, DEFAULT_POLICY)


def test_agent_in_ai_mode(tmp_path):
    m = {"kind": "new_opportunity", "company": "Lumen Labs", "role": "SDE", "job_type": "full_time", "ctc_lpa": 6.0}
    agent = Agent(student(), DEFAULT_POLICY, tmp_path, llm=Model(m), mode="ai",
                  decider=Decider({"verdict": "apply", "recommendation": "Fill it: good fit.", "reasons": ["fits"]}),
                  clock=lambda: datetime(2026, 12, 21))
    d = agent.handle("n", NOTICE)
    assert d.verdict is Verdict.APPLY and d.decided_by == "ai"
