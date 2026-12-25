# Evaluation sets

`sample/` holds five made-up notices written in the same style as real SRM Haveloc posts, with
labels. CI runs the evaluator on it so the format stays checked.

The real sets are not in this repository: 46 tuning notices, 19 held-out notices and 19 fresh notices copied from
the SRM Haveloc notice board (Aug–Dec 2026). They contain links the career centre asks students
not to share, so they stay on my laptop (`eval/real/`, `eval/holdout/` and `eval/fresh/` are git-ignored).
Results are in the main README.

Label format (`labels.json`):

```json
{"<id>": {"kind": "new_opportunity | registration_step | competition | event | general",
          "company": "Acme", "apply_by": "2026-10-04", "ctc_lpa": null, "stipend": 45000,
          "batches": [2027], "link": true}}
```

Run: `python -m spa.evaluate eval/sample` (rules only) or add `--model llama3.2`.
