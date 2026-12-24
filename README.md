# SRM Placement Agent

An agent that reads college placement notices, works out whether a student can and should apply, and then acts: it adds deadlines to the calendar, sets reminders and prepares applications, but anything submitted on the student's behalf waits for their approval.

## The problem

At SRM IST (and most Indian colleges), placement notices arrive through college mail, the placement portal and WhatsApp groups. Each one has its own deadline, pay, eligibility cutoffs and Google Form. Students:

- miss deadlines and registration forms buried in long mails,
- apply to drives they are not eligible for (batch, CGPA, 10th/12th cutoffs),
- don't realise how the college's placement rules affect them. Under SRM's **2X rule**, accepting an offer of X LPA means you can only sit for drives paying at least 2X afterwards, so one hasty acceptance can lock you out of better companies.

Existing tools mostly forward notices or tell you whether you were shortlisted. None of them understands the rules or takes action for you.

## What the agent does

```
notice (mail / portal text)
   │
   ▼
1. Understand   – a local language model (Ollama) turns the text into structured fields
                  (company, role, CTC, stipend, deadline, visit date, cutoffs). A rule-based
                  parser cross-checks it: any number the model reports must appear in the
                  notice, so it cannot invent a CTC or a cutoff. No model? Rules alone still work.
2. Check        – eligibility against the student's profile, and the placement policy
                  (2X rule, mass-recruiter exception, non-tech roles).
3. Decide       – APPLY, SKIP (with the exact reason) or NEEDS YOUR CALL
                  (missing details, non-tech role).
4. Act          – safe actions run at once: calendar entries (.ics), reminders.
                  Risky actions (tailoring/sending a resume, filling a form) are queued
                  for approval.
5. Notify       – a short daily summary of what to do, what was skipped and why.
6. Audit        – every step is logged to out/audit.jsonl.
```

Example summary from the sample notices:

```
APPLY (2)
- Nimbus Cloud Systems – Software Development Engineer Intern (14 LPA, apply by 28 Dec 10:00 AM)
    why: eligible on every stated criterion
    note: if you accept an offer here, you can only sit for drives paying at least 28 LPA afterwards (2X rule)

NEEDS YOUR CALL (2)
- Orbit Retail Tech – Sales Development Representative Intern (12 LPA, apply by 27 Dec 11:59 PM)
    note: non-tech role: an offer may block better tech drives; decide before applying

SKIPPED (2)
- Kestrel Labs – ML Engineer Intern (9.6 LPA)
    why: CGPA 8.4 is below the cutoff of 8.5
```

## Run it

```bash
pip install -r requirements.txt
# optional, for the language model:  ollama pull llama3.2  (and keep Ollama running)
python -m spa run --notices samples/notices --profile profile.example.yaml --now 2026-12-24T12:00
python -m spa run --notices samples/notices --profile profile.example.yaml --no-llm   # rules only
pytest -q
```

Outputs go to `out/`: `digest.txt`, `calendar/*.ics`, `pending_approvals.json`, `audit.jsonl`.

The placement rules live in `policy.example.yaml`, so another college can plug in its own.

## Design choices

- **Ask, don't guess.** If a notice doesn't state the company, deadline or pay, the agent asks instead of acting.
- **Model output is checked, not trusted.** Numbers must be present in the source text, and a model failure falls back to rules instead of crashing.
- **Human approval for anything irreversible.** Calendar entries are safe; submitting a form is not.
- **Free and local.** Runs on a laptop with Ollama; no paid API needed.

## Roadmap

- [x] Notice extraction (model + rules), eligibility, SRM placement policy, decisions, calendar files, approval queue, audit log, tests, CI
- [ ] Read notices straight from Gmail (placement-cell sender filter)
- [ ] Google Calendar sync and email/Telegram daily summary
- [ ] Approve or reject queued actions from the command line or a small web page
- [ ] Resume tailoring per job description; form filling after approval
- [ ] Shortlist checking in attached Excel files
- [ ] Evaluation set of real (anonymised) notices to measure extraction accuracy

## Related work

- [Placement Notifier](https://github.com/devdeep2003/Placement-Notifier) – Telegram alert when your name appears in a shortlist mail.
- [mftp](https://github.com/lakshz/mftp) – forwards IIT Kharagpur placement-portal notices by email.
- [apply-potato](https://github.com/coolbrother/apply-potato) – tracks off-campus job lists and filters them by eligibility.

This project differs by encoding the college's placement policy and by taking actions with an approval step, not just sending notifications.

## Limits

- Notice formats vary a lot; extraction is tested on the sample notices and common phrasings, not every format.
- The policy file reflects SRM's published rules as understood by the author; check the Career Centre's current notices.
