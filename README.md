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

### Dashboard

```bash
python -m spa web --profile profile.yaml      # then open http://127.0.0.1:8000
```

Three columns (Apply / Needs your call / Skipped) with the reason for every verdict, Approve and Reject
buttons for queued actions, "Check Gmail now", and your 2X-rule limit at the top. It runs only on your own
computer (127.0.0.1) and uses the same agent and approval queue as the command line.

![Dashboard](docs/dashboard.png)

### Real mail, Telegram and approvals

```bash
cp .env.example .env          # add your Gmail app password and Telegram bot details
python -m spa run --gmail --profile profile.yaml --telegram    # read new placement mails, send the summary
python -m spa pending                                           # what is waiting for your OK
python -m spa approve 01_nimbus_sde:3 --profile profile.yaml    # e.g. resume notes for that job
python -m spa reject 01_nimbus_sde:4
```

- Gmail is read over IMAP with an app password, in read-only mode, and each mail is processed once.
- Every APPLY item in the summary has a one-click "add to Google Calendar" link.
- Approving `tailor_resume` writes notes on which skills the job asks for that you have, and which you don't
  (so they are never claimed). Approving `fill_form` opens the form for you to check and submit yourself.

The placement rules live in `policy.example.yaml`, so another college can plug in its own.

## Design choices

- **Ask, don't guess.** If a notice doesn't state the company, deadline or pay, the agent asks instead of acting.
- **Model output is checked, not trusted.** Numbers must be present in the source text, and a model failure falls back to rules instead of crashing.
- **Human approval for anything irreversible.** Calendar entries are safe; submitting a form is not.
- **Free and local.** Runs on a laptop with Ollama; no paid API needed.

## Roadmap

- [x] Notice extraction (model + rules), eligibility, SRM placement policy, decisions, calendar files, approval queue, audit log, tests, CI
- [x] Read notices straight from Gmail (read-only IMAP, sender/keyword filter, each mail once)
- [x] Google Calendar links and Telegram daily summary
- [x] Approve or reject queued actions from the command line
- [x] Resume notes per job (matched skills vs gaps); form opened for the student after approval
- [x] Web dashboard (FastAPI + one HTML page) with approve/reject buttons
- [ ] Run on a schedule (cron / launchd)
- [ ] Full resume tailoring (reordered PDF per job)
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
