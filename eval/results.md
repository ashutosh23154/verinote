# VeriNote results on the reference case (Tonbo Imaging India Ltd)

Measured on 18 Dec 2026, commit after M5, on an Apple M4 laptop (16 GB). Reproduce with `./verinote run` and
`./verinote eval` (the evaluation needs the local answer key, which is never committed).

**How to read the accuracy numbers.** They are measured **against an AI-verified, human-spot-checked key**. The
team could not hand-build the full key in time. Instead, every row was verified independently of the pipeline,
straight from the RHP and the other sources, with the value, printed page and a short verbatim quote. The team
then spot-checks the 15 most critical fields by hand (D30). The same team built the key and the extractor, and
developed on this same document, so the two can share blind spots. A score of 100% on one IPO is evidence, not proof.
Generalisation to a second IPO has not been measured (see Limitations).

Human spot-check: *to be recorded by the team (date, reviewer, fields checked, result).*

## Results against the brief's evaluation criteria

| Criterion (weight) | Target | VeriNote on Tonbo | How it is measured |
|---|---|---|---|
| Extraction accuracy (20%) | ≥ 95% on mandatory fields | **122/122 value fields (100%)**, critical **38/38**; qualitative 16/16; correct abstentions 4/4; not-applicable 3/3 | `./verinote eval`: each reconciled value against the key, at printed precision (D31, D36) |
| Numerical accuracy (20%) | 100% for formula-driven calculations | **32/32** hand-checked metrics exact to 1e-6; **138/138** Excel formulas equal the Python value | Hand-computed metrics in the key; the saved workbook recalculated by an independent formula engine (`formulas`) |
| Source traceability (15%) | 100% of material facts linked | **100%** of values carry source file, printed page, PDF page and verbatim quote; 167 of 173 field values cited (the other 6 are flagged MISSING, never invented) | Every record's citation checked; the review screen opens the page with the value boxed |
| Policy compliance (15%) | All applicable limits tested; breaches and uncertainty flagged | **All 7 mandatory checks + 5 exposure/regulatory limits tested, + 9 qualitative conditions** routed to named reviewers. Breaches, unapproved inputs and missing data are flagged, never passed silently | Synthetic breach tests (market cap below ₹2,000 cr → FAIL, unknown rating → MANUAL_REVIEW) plus the Tonbo run |
| Output completeness (10%) | ≥ 90% of IC note sections populated | **21/21 (100%)** populated; the 2 committee-only sections (recommendation, sign-off) are left blank by design; **0** unverified numbers flagged by the guardrail | Section scorer and number guardrail (D44) |
| Productivity (10%) | ≥ 60% less first-draft time | VeriNote first draft: **108.5 s cold, 6.6 s warm**; reviewer action → new version in **≈ 1 s** | See "Run time" below; manual baseline timed by the team |
| Usability and auditability (10%) | Correct, approve, regenerate, version history | Override with mandatory reason → recalculation → new version with diff; reviewer confirmations; approve; hash-chained audit log with **Verify chain** and a tamper test | `tests/test_review.py` (7 tests) and the screenshots in `docs/screenshots/` |

## Policy results on Tonbo

Overall: **BLOCKED_MANUAL_REVIEW**. If unblocked it would be **CONDITIONAL**. Before allotment it can never be
ALL_CHECKS_PASS, because the stop-loss is a rule for after the purchase (D39).

| Rule | Status | Why |
|---|---|---|
| Rating ≥ BBB− with Stable outlook | PASS | The rating found is a bank-loan rating, and the result says so (D1) |
| Post-issue market cap ≥ ₹2,000 cr | PASS | ₹3,809.26 cr at the lower band; break-even price ₹349.15 |
| Profitable in each of the last 3 full years | PASS | FY2024–FY2026 restated PAT positive; the June-quarter loss is shown as a note (D6) |
| Post-issue free float ≥ 10% | PASS | 21.25% (14.88% also excluding anchor lock-in), clause EQ-ML-OL-2 (D4) |
| Bank holding < 1% | CONDITIONAL | Depends on allotment; PASS from 25× oversubscription upwards |
| Industry/group allotment ≤ ₹50 cr | MANUAL_REVIEW | The bank's existing defence exposure is not in the package |
| 5% stop-loss | CONDITIONAL | Post-purchase rule; trigger prices given |
| Internal and RBI limits (5) | PASS, flagged | Computed from bank figures that are not yet approved |
| Qualitative conditions (9) | Pending | Each needs a named reviewer's confirmation with evidence |

## Run time (productivity)

| Step | Time |
|---|---|
| Full pipeline, cold (OCR of the 13-page policy scan and both price-band ads from scratch) | **108.5 s** (parse 106.0 s, of which almost all is OCR) |
| Full pipeline, warm (OCR cached by file checksum), 3 runs | **6.6 s** each (parse 4.3 s, generate 1.9 s) |
| Ingest 15 documents (checksums, tiers, confidentiality) | 0.1 s |
| Reconcile 195 candidates → 158 field values; calculate 141 metrics; 21 policy tests | < 0.1 s |
| Reviewer override → recalculate → regenerate Excel, IC Note, exception report as a new version | 1.0 s |
| Reviewer confirmation → new version | 1.0 s |
| Version diff / audit chain verification | < 0.01 s |

Manual first-draft baseline: *timed by the team; to be inserted here.* Saving = 1 − (VeriNote draft time + review
time) ÷ manual time. The fair comparison includes the analyst's review of VeriNote's draft, not just the machine
time.

## What the run produced

- 15 documents ingested: 7 public, 3 internal, 4 confidential, 1 licensed. The RHP has 554 pages.
- 195 source candidates, reconciled into 158 field values: 123 verified, 18 corroborated by a second source,
  11 needing review, 6 missing. There were 17 exceptions, 10 of which block the conclusion.
- 141 metrics in `Decimal`, each with formula, inputs and lineage. All 7 accounting-identity checks pass.
- IPO Working (.xlsx) with live formulas, IC Note (.docx) with an inline citation after every fact, exception
  report (.md), and the audit log.

## Failure cases and weak spots (honest list)

1. **Single-pass OCR misreads digits in the scanned price-band ads.** For example, a share count was read with
   one wrong leading digit. Re-reads at higher resolution disagreed with each other, so majority voting was not
   safe. Fix: a reading is accepted only when the ad's own arithmetic confirms it (shares × price = printed
   market cap); otherwise it is never used as evidence (D25). This works on Tonbo. It depends on the ad printing
   enough figures to cross-check.
2. **The OCR'd policy scan loses bullet structure.** Clauses are located by short generic phrases (D28). Three
   "Other conditions" bullets were first mapped to the wrong clause. A test caught it and it was fixed (D40).
3. **Bank-internal inputs are not in the package.** Net worth, existing exposures and the proposed amount exist
   only in the sample workbook, so they are tagged SAMPLE_DERIVED and every limit computed from them is flagged
   PROVISIONAL (45 metrics). The bank would supply these from its own systems.
4. **Genuinely missing data (6 fields):** NAV per share for FY2024/FY2025, subscription by category, existing
   defence-sector allotment, cost of funds and the RBI defaulter check. They are flagged and never invented. Two
   of them block the conclusion.
5. **Three metric exceptions, by design:** stub-period cash conversion has a negative denominator (NEG_DENOM);
   stub-period year-on-year growth is not comparable with a full year (NON_COMPARABLE); the group-cap
   break-even oversubscription needs the missing defence exposure (MISSING_INPUT).
6. **Problems in the RHP itself, surfaced and not corrected (D35):**
   - Risk factor 3 gives the top ten suppliers as 164.00% of total expenses for one period, which can't be right.
   - The cover page lists 10 selling shareholders, who sum to 12,023,546 shares. The full list (printed p. 458)
     sums to the 12,174,046 shares offered.
7. **Not yet opened in Microsoft Excel.** The workbook passes an independent recalculation of all 138 formulas,
   but nobody has opened it in Excel itself, because there was no Excel on the build machine.
8. **Generalisation untested.** All parsing rules were developed on Tonbo. A second IPO would show which table
   readers are too tuned to this RHP's layout.
9. **Demo-mode masking errs towards hiding.** A public number that happens to equal a denylisted internal number
   is masked too (D46).

## Where our figures differ from the sample IPO Working

The sample IPO Working and IC Note were very useful for format, field list and logic. In a few places our
figures differ. These are differences of convention or source reading, not errors on either side. We list them
so a reviewer can see each choice, and we never use sample values as evidence. Values from the sample are
deliberately not reproduced here.

| Item | Sample's approach | VeriNote's approach | Basis |
|---|---|---|---|
| Allotment date and money-blocked days | Uses the refund / credit-to-demat date | Uses the basis-of-allotment date, so funds are blocked one day less | RHP indicative timetable |
| Issue size at the lower band | Employee discount not applied at the lower band | Applies the employee discount at both ends of the band (difference under 0.02%) | RHP offer structure |
| P/E | Price ÷ EPS recomputed on post-issue shares | Price ÷ reported diluted EPS, matching the ratio printed in the price-band ad (78.83× upper, 74.89× lower); the computed basis is shown alongside (D33) | Price-band ad |
| P/B | Net worth plus offer proceeds | Net worth only: in a pure offer for sale the proceeds go to the selling shareholders, not the company (D17) | RHP offer structure |
| Existing exposure total | A total marked tentative | Taken from the CME summary, with the difference raised as an exception | CME summary (30 Sep 2026) |
| Unit conversion | Truncates when converting ₹ million to crore | Exact `Decimal`, rounded only for display; ₹0.01 cr tolerance when comparing (D31) | — |
