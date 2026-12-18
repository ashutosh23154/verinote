# Building the verified answer key (team task, M0)

The sample IPO Working and IC Note are **not evidence**. Our accuracy numbers are measured against an answer key
in which every value has been found by a person in a primary source, with its page.

1. Generate the workbook (once; it refuses to overwrite a filled one):
   `.venv/bin/python scripts/make_answer_key_template.py`
   → `data/local/answer_key/tonbo_answer_key.xlsx` (gitignored, confidential).
2. Read the `instructions` sheet. Split rows by `group` between the two verifiers.
3. For each row: find the value in the RHP (or NSE page, price-band ad, anchor letter, rating rationale, policy
   extract, CME deck), record the value as printed, the unit from the table caption, printed and PDF page, a short
   verbatim quote, and a verdict. On the `metrics` sheet, compute `hand_value` yourself from verified inputs.
4. Anything that differs from the sample gets verdict `CORRECTED` and a one-line note. Anything you cannot find
   anywhere gets `NOT_IN_SOURCE`.
5. Never paste values from this workbook into the repo, chat tools or slides without checking with the lead:
   internal bank figures stay masked in anything public.

## First pass done by Claude (18 Dec)

All rows now carry a value, page and quote from a direct read of the sources, tagged `verified_by:
claude_independent` (D30). Human job now: spot-check the highest-risk rows against the PDF pages, then set
`verified_by` to your initials on each row you confirm and correct any row you disagree with (add a note). Results
must say "against an AI-verified, human-spot-checked key".
