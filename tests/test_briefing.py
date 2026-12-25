"""'What you need to know today' from chats: parsing, cleaning, grouping, relevance."""
from datetime import datetime

from spa.briefing import (Message, build, cluster, facts_from, is_noise, parse_plain, parse_whatsapp, redact)

ANDROID_EXPORT = """12/12/26, 4:17 pm - Riya: Did anyone get the Infosys registration mail?
12/12/26, 4:18 pm - Arjun: I haven't received it yet
12/12/26, 4:18 pm - Meera: Haven't received the Infosys mail either
12/12/26, 4:19 pm - Kabir: +1
12/12/26, 4:20 pm - Sana: same
12/12/26, 4:25 pm - Dev: Check spam, the placement team said the mail went to the old gmail
which we gave in 3rd year
12/12/26, 4:30 pm - Riya: <Media omitted>
12/12/26, 4:31 pm - Tara: ok
"""

IOS_EXPORT = "[21/12/26, 9:15:03 PM] Ankit: Cognizant test had a technical glitch for me\n"


def test_parse_whatsapp_both_formats_and_drop_names():
    msgs = parse_whatsapp(ANDROID_EXPORT, "Placement group")
    assert len(msgs) == 8 and msgs[0].source == "whatsapp"
    assert "Riya" not in msgs[0].text
    assert msgs[5].text.endswith("in 3rd year")          # continuation line joined
    assert parse_whatsapp(IOS_EXPORT)[0].text.startswith("Cognizant test")


def test_noise_and_redaction():
    for t in ["+1", "same", "ok", "Any update??", "😭🥲", "<Media omitted>", "Loading message…"]:
        assert is_noise(t), t
    assert not is_noise("I haven't received the Infosys mail")
    r = redact("Name: Asha Kumar / Reg no: RA2311003040078 / mail asha@x.com, 9876543210 I faced a technical issue")
    assert "Asha" not in r and "RA23" not in r and "@" not in r and "9876543210" not in r
    assert "technical issue" in r
    assert "Rohan" not in redact("Good evening sir, I am Rohan Mehta, I did not receive the link")


def test_agreement_counts_and_answer_is_found():
    msgs = parse_whatsapp(ANDROID_EXPORT)
    clusters = cluster(msgs, ["Infosys"])
    top = clusters[0]
    assert top.company == "Infosys" and top.topic == "not_received"
    assert top.count >= 4                                  # two reports plus '+1' and 'same'
    facts = facts_from(clusters, ["Infosys"])
    assert "Infosys" in facts[0].text and "spam" in facts[0].text.lower()


def test_routine_topics_only_for_my_drives():
    msgs = [Message("Mark your attendance in Haveloc before 2 PM", "haveloc chat", "Cognizant - GenC - Round 1"),
            Message("Attendance not getting marked for me", "haveloc chat", "Cognizant - GenC - Round 1")]
    assert facts_from(cluster(msgs, []), ["Infosys"]) == []
    assert facts_from(cluster(msgs, []), ["Cognizant"])[0].topic == "attendance"


class FakeSummarizer:
    def summarize(self, prompt):
        assert "Riya" not in prompt                        # names never reach the model
        return {"fact": "Infosys mail missing for many; check spam and your old Gmail."}


def test_model_writes_the_fact_when_available():
    facts = facts_from(cluster(parse_whatsapp(ANDROID_EXPORT), ["Infosys"]), ["Infosys"], FakeSummarizer())
    assert facts[0].text.startswith("Infosys mail missing")


def test_build_has_do_now_for_my_drives_only():
    decisions = [
        {"company": "Infosys", "title": "Register on company link", "kind": "registration_step", "verdict": "apply",
         "apply_by": "2026-12-26T09:00:00", "link": "https://x"},
        {"company": "Orion", "title": "Fill form", "kind": "registration_step", "verdict": "apply",
         "apply_by": "2026-12-26T10:00:00"},
        {"company": "Infosys", "title": "Old", "kind": "registration_step", "verdict": "apply",
         "apply_by": "2026-12-01T10:00:00"},
    ]
    b = build(parse_plain("## Infosys - SE\nI haven't received the mail\nnot received yet\n"), decisions,
              ["Infosys"], datetime(2026, 12, 25, 12))
    assert [d["company"] for d in b["do_now"]] == ["Infosys"]
    assert b["stats"]["messages_read"] == 2 and b["facts"]
