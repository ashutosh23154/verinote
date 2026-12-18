# VeriNote: slide content pack

Numbers and key messages for each slide of the final deck. Every number here is from `eval/results.md`
(measured 18 Dec 2026 on Tonbo). Screenshots are in `screenshots/` (demo mode: bank-internal figures masked).
The architecture diagram is `architecture.png` (source `architecture.html`, which can be edited and re-rendered).

House rules for the deck:
- Always label accuracy "against an AI-verified, human-spot-checked key".
- Never say VeriNote recommends investing; it prepares and checks, and the Investment Committee decides.
- Don't show unmasked internal bank figures or any value taken from the sample IPO Working.

---

## 1. Title

- **VeriNote**: every number traced to its page, every policy rule tested, every decision left to a human.
- Team BaseCase, IIIT Delhi (Ashutosh Tiwari, Antriksh Mahato, Dipanshu Parasrampuria, Jatin Kumar).
- AUreka, Theme 2: IPO Working and IC Note automation.

## 2. The problem

- Before the bank invests in an IPO, a DCM analyst reads a **554-page RHP**, the anchor filing, exchange pages,
  newspaper price-band ads and the bank's Investment Policy. They then build an Excel IPO Working and write an
  IC Note by hand.
- Risks: units switch between ₹ million, lakh and crore; numbers get copied by hand; policy checks are spread
  across a 13-page scanned policy; there is no record of who changed what.
- One wrong unit or copied number can mislead a credit decision.
- Speaker note: the reference case is Tonbo Imaging (defence electronics), a pure offer for sale of 12,174,046
  shares. The price is blank in the RHP, so the band comes from the ads and the anchor price from the anchor letter.

## 3. Our solution in one line

- A careful research assistant: it **reads every document, extracts facts with page citations, does all the
  maths in code, tests every policy rule, drafts the Excel and the memo, flags problems, and logs every human
  change.**
- Three promises:
  1. **Cite or abstain.** Every value has source, page and a verbatim quote; missing means flagged, never invented.
  2. **No LLM arithmetic.** Everything is Python `Decimal` on unrounded values; rounding happens only for display.
  3. **The human decides.** Recommendation fields are left blank; disagreeing sources go to a reviewer.

## 4. Key features

- **Click-to-source:** click any number and see the RHP page with that number boxed. Screenshot:
  `02_fields_click_to_source.png`.
- **Policy engine:** 7 mandatory checks, 5 exposure and regulatory limits and 9 qualitative conditions, each
  with its policy clause. Statuses are PASS / FAIL / CONDITIONAL / MANUAL_REVIEW. Screenshot: `03_policy.png`.
- **Allotment scenarios:** what the result looks like at 25×, 50×, 75× and 100× oversubscription. Screenshot:
  `04_confirmations_scenarios.png`.
- **Live Excel:** every metric is a real Excel formula on named input cells, so a reviewer's override
  recalculates the whole workbook.
- **IC Note** with an inline citation after every fact and a guardrail that flags any number it cannot trace.
- **Review loop:** override with a mandatory reason, recalculate, get a new version and a diff, approve.
  Screenshots: `05_version_diff.png`, `05b_version_diff_metrics_policy.png`.
- **Tamper-evident audit:** a hash-chained log with "Verify chain" and a live tamper test. Screenshot:
  `06_audit_verify_chain.png`.

## 5. Architecture

- Diagram: `architecture.png`.
- Pipeline: ingest (checksum, tier, confidentiality) → parse (text, tables, OCR in English and Hindi, RHP
  section map) → extract (field catalogue, units only from table captions) → reconcile (source hierarchy,
  ×10/×100/×1,000 checks, conflicts become exceptions) → calculate (141 metrics) → policy (YAML rules plus
  clauses) → generate (xlsx, docx, exception report) → human review and audit.
- Data objects are exactly the brief's five schemas: ExtractedFieldRecord, CalculatedMetricRecord,
  ComplianceTestRecord, ICNoteSection, AuditEvent.
- Stack: Python 3.11, Pydantic, PyMuPDF, Tesseract, openpyxl, python-docx, Streamlit, pytest (155 tests).
- **The LLM is optional.** The full pipeline runs with no API key.

## 6. Demo walkthrough (live, about 5 minutes)

1. `./verinote run`: the first draft is ready in about 7 s (OCR cached). Show the console summary.
2. **Overview** (`01_overview.png`): overall **BLOCKED_MANUAL_REVIEW**, **CONDITIONAL** once unblocked, with
   the reasons listed.
3. **Fields & sources** (`02_...`): click PAT FY2025 and the RHP page appears (printed p. 89) with 727.57 boxed.
   Mention that the table caption says ₹ million, so the value is ₹72.76 cr.
4. **Policy** (`03_...`): market cap ₹3,809.26 cr at the lower band against the ₹2,000 cr floor gives PASS;
   free float 21.25% gives PASS (clause cited). The ₹50 cr industry rule shows MANUAL_REVIEW because the
   defence exposure is not in the package.
5. **Confirm a condition** (`04_...`): the listing check turns ✅, pending confirmations go from 9 to 8, and an
   audit event is written.
6. **Override** PAT FY2026 with a reason. In about 1 s, v2 appears: 1 field, 9 metrics and 1 policy result
   change (`05_...`). Open the regenerated Excel and IC Note v2.
7. **Audit** (`06_...`): "Verify chain" shows the chain is intact; the tamper test shows exactly where an
   edited event breaks it.
8. Optional stress test: set the price low enough that market cap falls below ₹2,000 cr, and the rule flips
   to FAIL (POLICY_BREACH).

## 7. Results (measured, not claimed)

| Brief criterion | Target | VeriNote on Tonbo |
|---|---|---|
| Extraction accuracy | ≥ 95% | **122/122** value fields; **38/38** critical |
| Numerical accuracy | 100% | **32/32** hand-checked metrics; **138/138** Excel formulas = Python |
| Source traceability | 100% | **100%** of values cited (6 missing values flagged, never invented) |
| Policy compliance | all limits tested | **7 + 5 rules tested, 9 qualitative conditions routed**; breaches and uncertainty flagged |
| Output completeness | ≥ 90% | **21/21** IC note sections (+2 left blank for the committee); **0** guardrail flags |
| Productivity | ≥ 60% less time | First draft **6.6 s warm / 108.5 s cold**; **≈ 1 s** per reviewer action; manual baseline: *team's timing* |
| Usability and auditability | correct, approve, regenerate, history | All present, plus a tamper-evident audit log |

- Footnote: accuracy is against an AI-verified, human-spot-checked key, on the one IPO we developed on. We say
  that openly.
- **Honesty slide content:** we found and flagged problems in the RHP itself (the top ten suppliers shown as
  164% of total expenses; the cover page listing 10 sellers who don't sum to the offer size). We also list where
  our conventions differ from the sample working: allotment date, employee discount at the lower band, P/E
  basis, P/B in a pure offer for sale. Each comes with its source.

## 8. Innovations

1. **Arithmetic-gated OCR:** a digit read from a scanned newspaper ad is accepted only if the ad's own maths
   (shares × price = printed market cap) confirms it. Single-pass OCR had misread a leading digit.
2. **Units from captions only**, plus automatic ×10/×100/×1,000 mismatch detection between sources.
3. **Policy as code with clause citations.** The policy text is read from the bank's scan at runtime, and
   internal thresholds stay in a local file, not in code.
4. **Excel parity proof:** an independent engine recalculates the saved workbook and compares every formula
   with Python (138/138).
5. **Scenario statuses:** the committee sees today's result and what it becomes after allotment.
6. **Tamper-evident review:** every override needs a reason, creates a versioned diff and adds to a
   hash-chained log.
7. **Public-repo safety by construction:** a denylist pre-commit check, and OCR of every committed screenshot.

## 9. Deployment and cost (for the bank)

- AWS Mumbai or Hyderabad (data stays in India). Private subnets, no internet egress, bank SSO in front of the
  review screen with analyst / checker / auditor roles.
- Pipeline workers on ECS Fargate (scale to zero), documents and outputs in S3 encrypted with KMS, versions and
  audit in RDS PostgreSQL, and a daily audit export to S3 Object Lock (WORM).
- **Cost:** under **US$0.02 per IPO note** in compute (about 5 min of 2 vCPU, mostly OCR); the always-on platform
  is about **US$100–150 a month**. No GPU, and no LLM needed. These are rough on-demand list-price estimates; check
  them in the AWS Pricing Calculator before quoting them to the jury.
- An optional LLM narrative can run in-region (for example Bedrock), sees public material only, and is off by
  default.

## 10. Impact and next steps

- The analyst's time moves from copying and checking to judging: the first draft is ready in seconds, and every
  number can be checked in one click.
- Fewer silent errors: units, conflicts and missing data are flagged instead of passed through.
- An audit-ready trail for the Investment Committee and internal audit.
- Next steps: run on a second IPO to measure generalisation; connect approved internal figures (net worth,
  exposures) from the bank's systems; SSO and role-based access; open the IPO Working in Excel as part of CI.
