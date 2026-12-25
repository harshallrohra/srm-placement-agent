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
   Type         – sorts each portal post into: new job / next step for a drive you applied to /
                  competition / event (talk, test) / information. Only 1 in 5 real SRM notices
                  is a new job, so this matters as much as reading the pay.
3. Decide       – APPLY, SKIP (with the exact reason) or NEEDS YOUR CALL
                  (missing details, non-tech role). A "next step" notice with a deadline is
                  urgent: missing it drops you from a process you are already in.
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
buttons for queued actions, "Check Gmail now", a **Paste a notice** box (copy any Haveloc or WhatsApp notice,
paste it, get a verdict and the deadline in your calendar), and your 2X-rule limit at the top. It runs only on your own
computer (127.0.0.1) and uses the same agent and approval queue as the command line.

![Dashboard](docs/dashboard.png)

### For SRM students: try it in 5 minutes

You need Python 3.10+. Ollama is optional (without it the agent uses rules only).

```bash
git clone https://github.com/harshallrohra/srm-placement-agent && cd srm-placement-agent
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp profile.example.yaml profile.yaml                     # put in your batch, branch, CGPA, 10th/12th %
python -m spa web --profile profile.yaml                 # open http://127.0.0.1:8000
```

Paste notices from Haveloc into the box. Everything stays on your laptop. If it gets one wrong,
open an issue with the notice text (remove links and names) and what it should have said.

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

## Accuracy on real SRM notices

I copied 65 real notices from the SRM Haveloc notice board (Aug–Dec 2026) and labelled each by hand:
type, company, deadline, pay, batch and whether it has a link. Only 13 of the 65 were new job
notices; the rest were registration follow-ups (18), competitions (16), events (13) and
information (5). Only 9 stated any pay. The sample notices I started with looked nothing like this.

I improved the rules on 46 of them and kept 19 aside, labelled only after the rules were frozen.
I read those 19 while labelling, so it isn't a perfectly blind test; new notices will be the real check.

| | Old version, tuning set (46) | New rules, tuning set (46) | Old version, held-out (19) | New rules, held-out (19) | Model + rules, held-out (19) |
|---|---|---|---|---|---|
| Notice type correct | – | 98% | – | 47% | **84%** |
| Company correct | 17% | 93% | 11% | 84% | **100%** |
| Deadlines found | 11 of 32 | 32 of 32 | 1 of 10 | 5 of 10 | 5 of 10 |
| Wrong deadlines given | 1 | 0 | 0 | 0 | **0** |
| Pay found (when stated) | 7 of 9 | 9 of 9 | – | – | – |
| Pay invented | 0 | 0 | 0 | 0 | 1 (prize read as stipend) |
| Every field correct | 0 of 46 | 41 of 46 | 0 of 19 | 7 of 19 | **12 of 19** |

The old version had no notice type, so that row starts empty. "Model" is llama3.2 (3B) on Ollama, CPU only.

**Fresh test (25 Dec).** After fixing the misses above, I froze the code and labelled 19 more notices
(9–23 Dec) that it had never seen, before running anything:

| | Rules only | Model + rules |
|---|---|---|
| Notice type correct | 21% | 68% |
| Company correct | 89% | **100%** |
| Deadlines found | **7 of 7** | **7 of 7** |
| Wrong deadlines given | 0 | **0** |
| Pay found (when stated) | 1 of 1 | 1 of 1 |
| Every field correct | 4 of 19 | 13 of 19 |

Deadlines, companies and pay held up on new data. Notice type is the weak spot: this batch was mostly
interview schedules and "mark your attendance" posts, and the model calls attendance posts "information"
instead of a step you must do. That is the next fix, to be checked on another fresh batch.

What this taught me:

- **The rules overfit.** 98% on the notices I tuned on, 47% on held-out ones. Telling a follow-up from a
  new job is a language problem, so the model now picks the type and the rules keep the dates and numbers.
- **The model still needs checking.** On one competition it read the prize money as a stipend. The number
  was in the text, so the old check passed it. Fixed: a pay figure from the model must now sit next to
  "stipend" or "CTC", and not next to "prize" or "worth".
- **Relative deadlines are common.** "Deadline: Today 2 PM" only makes sense with the date the notice was
  posted, so the parser now uses it, and gives no date at all when it doesn't know (0 wrong deadlines).
- **Held-out data finds crashes.** The first held-out run crashed on a time written as "6 30 pm". Now an
  odd time falls back to end of day.
- **Deadline recall on new notices was only 5 of 10.** The misses were phrasings like "before EOD today",
  "before tomorrow at 9:00 AM" and "extended until 30th August". Fixed: those 19 notices now give 10 of 10
  deadlines, still with no wrong ones. Because I fixed them by looking at that set, it no longer counts as
  unseen; the next batch of new notices is the honest test.

The real notices stay off GitHub: they include links the career centre asks students not to share.
`eval/sample/` has five made-up notices in the same style, so anyone can run the evaluator:

```bash
python -m spa.evaluate eval/sample                    # rules only
python -m spa.evaluate eval/holdout --model llama3.2  # with your own labelled notices
```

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
- [x] Evaluation on 65 real SRM notices, with a held-out set (see above)
- [x] Notice types (new job / next step / competition / event / information) and a paste box for Haveloc notices
- [x] Fix held-out deadline misses ("before EOD today", "before tomorrow at 9 AM", "extended until …")
- [x] Pay must sit next to "stipend"/"CTC" (stops prize money being read as pay)
- [x] Measure again on a fresh set of notices the code had never seen (19 notices, 25 Dec)
- [ ] Treat "mark your attendance" posts as a step you must do, not information

## Related work

- [Placement Notifier](https://github.com/devdeep2003/Placement-Notifier) – Telegram alert when your name appears in a shortlist mail.
- [mftp](https://github.com/lakshz/mftp) – forwards IIT Kharagpur placement-portal notices by email.
- [apply-potato](https://github.com/coolbrother/apply-potato) – tracks off-campus job lists and filters them by eligibility.

This project differs by encoding the college's placement policy and by taking actions with an approval step, not just sending notifications.

## Limits

- Accuracy above comes from 65 notices from one college over five months. Other colleges write differently.
- The policy file reflects SRM's published rules as understood by the author; check the Career Centre's current notices.
