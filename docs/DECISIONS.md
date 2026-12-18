# Decisions and assumptions

Every assumption VeriNote makes, why, and who agreed. Newest at the bottom of each section.
This file is public: it never states internal bank figures or values taken from the sample outputs.

Status: **T** = agreed by the team, **P** = proposed by the lead engineer, awaiting review.

## Policy interpretation

**D1. Rating of bank facilities counts as the issuer rating (T, 18 Dec).**
The policy asks for the *issuer's* long-term rating ≥ BBB− with a Stable outlook (Investment Policy, item vi
"Equity – IPO/FPO/OFS/QIB", row "Rating", printed p. 40). The only rating in the package (Crisil, Aug 2026) rates
Tonbo's *bank facilities*, not the issuer. Treated as PASS with a visible basis note ("rating of bank facilities
used as the issuer's long-term rating"). Setting `rating_bank_facility_treatment: MANUAL_REVIEW` in
`config/policy/investment_policy.yaml` switches this to require reviewer confirmation.

**D2. Limits are tested on the application amount, allotment shown alongside (T, 18 Dec).**
While bids are open the full application amount is blocked, and the sample working tests limits on it. Each limit
shows headroom before the bid, after the application, and after expected allotment per oversubscription scenario.

**D3. Overall status stays BLOCKED_MANUAL_REVIEW until a reviewer confirms the qualitative rules (T, 18 Dec).**
The governance documents say missing or uncertain policy inputs block an automated conclusion. Qualitative rules
(minimum track record, no material litigation, no default, listing, no conflict of interest, takeover regulations,
BR Act s.19(2), RBI defaulter list) and the policy version itself need a reviewer attestation with a reason. The
demo shows the confirm step and the status recomputing afterwards.

**D4. Free-float definition and the 21.25% figure (T, 18 Dec).**
Clause: Investment Policy, item vi "Equity – IPO/FPO/OFS/QIB", row "Other limits", bullet 2, printed p. 40
(extract PDF p. 5): free float of at least 10% post-IPO, *excluding promoter holding and lock-in shares*.
- **Primary basis: shares offered in the IPO ÷ post-issue shares** = 12,174,046 ÷ 57,282,100 = **21.25%**.
  Reason: every pre-offer share that is not sold in the offer is either promoter-held or locked in for six months
  from allotment under SEBI ICDR Regulation 17 (RHP, Capital Structure, printed p. 121). So after the IPO, the
  shares free to trade are the offered shares.
- Shares exempt from that lock-in (the RHP names two SEBI-registered AIFs under Reg. 17(c)) would only *raise*
  the free float, so the primary basis is a floor on that point.
- **Conservative basis: also exclude anchor shares**, which are locked in for 30/90 days:
  (12,174,046 − 3,648,013) ÷ 57,282,100 = **14.88%**.
- Status: PASS if both bases meet the threshold, CONDITIONAL if only the primary basis does, FAIL if neither.
  Tonbo passes on both. The note, the Excel and the policy sheet all use this same wording.
- Quantified (18 Dec, M2): the lock-in-exempt AIF holdings are Yali Deeptech Fund I 2,400,000 and Tenacity Ventures
  Fund–I 640,000 (RHP printed p. 127; exemption p. 121), neither selling. Counting them, free float is
  (12,174,046 + 3,040,000) ÷ 57,282,100 = 26.56%, or 20.19% excluding anchor shares. These appear as information
  beside the two floor bases above, which remain the policy-test figures. Locked-in shares after the offer:
  57,282,100 − 12,174,046 − 3,040,000 = 42,068,054.
- Why not post-issue public shareholding (about 85% for Tonbo)? It counts locked-in pre-IPO investors as
  "public", which the policy explicitly excludes.

**D5. Holding < 1% and ₹50 crore industry/group rules depend on allotment (P; defence exposure T, 18 Dec).**
Allotment is unknown until the book closes. If full allotment of the bid would still comply → PASS; otherwise
CONDITIONAL, showing the break-even QIB oversubscription needed to comply. The bank's existing defence-sector
allotment is not in the package, so the ₹50 crore rule is **MANUAL_REVIEW by default**. A reviewer may enter an
estimate with provenance REVIEWER_ESTIMATE (used in the demo); the rule then computes a status that is always
labelled as resting on an estimate and cannot count towards ALL_CHECKS_PASS until the input is approved.

**D6. Profitability uses full financial years only (P).**
"Profitable in each of the preceding 3 years" is tested on restated consolidated PAT for the last three FYs. A loss
in a stub period (Tonbo: quarter ended 30 June 2026) is reported as a risk note, not a rule failure. The policy's
exemption (defined in the local internal policy file) is a reviewer setting, asked only when it changes the result.

**D7. Stop-loss is a post-purchase monitoring rule (P).**
Policy "VI. Stop Loss Limits", row "Equity-IPO Mainline / SME": 5% from acquisition price (printed p. 46). Before
allotment it is always CONDITIONAL; we report the trigger price at lower band, upper band and anchor price.

**D8. The policy extract carries no version or date (P).**
So `policy_version_confirmed` is a required attestation (see D3).

**D9. "Not on RBI defaulter list" is not in the policy extract (P).**
It appears in the sample IC note template. Kept as an attestation, labelled "template practice, clause not found
in the extract provided".

**D10. SME IPOs use their own thresholds (P).**
The policy has a separate SME section (item vii, printed p. 42) with different limits and conditions. The SME
profile is selected by the issue-profile setting, no code changes; its thresholds are internal (see D19).

## Sources, citations and units

**D11. Source tiers per field (P).** Governance hierarchy: RHP (1) > exchange/issuer/lead-manager filings (2) >
anchor filing (3) > Investment Policy (4) > approved public snapshots (5) > previous notes (6, never evidence).
The issuer's price-band advertisement is an issuer filing (tier 2). The Crisil rating rationale is not an
exchange or issuer filing; it is treated as approved public information (tier 5), facts cited, text never copied.
Tiers only decide which value is *proposed*; any disagreement still raises an exception for the reviewer.

**D12. Citations show the printed page and link to the PDF page (P).** Bankers cite printed page numbers. For the
Tonbo RHP printed page = PDF page − 5; the offset is detected per document from page footers, not hard-coded.

**D13. Units (P).** Canonical money unit is ₹ crore (the bank's working unit). The raw value and the unit from the
table caption are always stored. Ratios are stored as fractions and displayed as percentages. A unit is never
inferred from a number's size.

**D14. Price-band ads need OCR (P).** Their text layer uses an unmapped font encoding, so the extracted text is
unusable; they are OCR'd (English; Hindi for Jansatta) like the scanned policy extract.

## Internal inputs and the sample outputs

**D15. Internal bank figures are approved inputs, not extracted facts (P).** Net worth, paid-up capital and
reserves, capital funds, existing exposures and the proposed amount have no source in the public package; some
exist only in the sample IC note. They live in `data/local/approved_inputs.yaml` (gitignored) with owner, as-of
date and approver. Values whose source is the sample are tagged SAMPLE_DERIVED; checks using them cannot reach
ALL_CHECKS_PASS until a reviewer approves the input.

**D16. The sample outputs are an answer key to verify, not evidence (T).** The team builds a verified answer key
(`data/local/answer_key/`) by finding each sample value in a primary source. We report agreement with the raw
sample and with the verified key separately. Inconsistencies found so far in the sample (details stay local):
price-to-book adds OFS proceeds to net worth; a net-worth figure not traceable to the RHP; peer RoNW column
duplicating EPS; director designations differing between body and annexure; profitability guideline (2 vs 3
years); two different existing-exposure totals; lower-band issue size ignoring the employee discount; P/E differs
from the issuer's advertised figure because of EPS rounding.

**D23. Grey-market premium is unverified (T, 18 Dec).** The package holds only links to InvestorGain and Chittorgarh,
no snapshot. Any GMP figure is entered by a reviewer, shown as UNVERIFIED with source, timestamp (or "no timestamp")
and a non-reliance caveat, and never feeds a policy check. No scraping.

**D17. P/B never adds OFS proceeds to net worth (P).** OFS money goes to the selling shareholders. Only fresh-issue
proceeds increase the company's net worth.

## Data safety and AI

**D18. Public-repo safety (T).** `data/`, `.env`, `runs/` and generated outputs are gitignored. A pre-commit hook
(`scripts/check_public_safety.py`) blocks commits containing a confidential path, a secret, an unlisted office/PDF
binary, or any term from a local denylist built from the internal inputs and the sample outputs. No sample-output
value or anything from the sample workbook's personal-data sheet is committed. Demo mode masks internal figures
in screenshots and published results.

**D19. Only public thresholds are committed (T, 18 Dec).** `config/policy/investment_policy.yaml` holds clause
references, the seven thresholds stated in the public brief (BBB− Stable, ₹2,000 crore, 3 profitable years, 10% free
float, holding below 1%, ₹50 crore industry/group, 5% stop-loss) and public RBI regulatory limits. Every
bank-internal threshold (internal IPO limits, SME thresholds, exemptions, track-record periods) is a named
parameter whose value lives in `data/local/internal_policy.yaml` (gitignored). A placeholder
`config/policy/internal_policy.example.yaml` is committed; the loader prefers the local file, and any rule whose
parameter is missing reports MANUAL_REVIEW. The internal values are added to the public-safety denylist. Verbatim
clause text is never committed: it is OCR'd from the extract at run time.

**D20. The LLM is optional and only sees public material (P).** The pipeline runs fully without an API key. When
enabled, the LLM receives public RHP text and verified-fact JSON only, never the policy extract, CME data or
approved inputs (the package's Read Me forbids uploading confidential files to unapproved AI services). Its
narrative is labelled as AI-generated and every number in it is checked against verified facts.

**D21. The organisers' brief PDF is not committed (P).** It is their document; the README links to the hackathon.

## Tooling

**D22. Python 3.11 via uv; `formulas` for Excel parity (P).** The machine's default Python is 3.14 (some
dependencies lack wheels). LibreOffice is not installed, so Excel-vs-Python parity uses the `formulas` library to
recalculate the generated workbook.

## Parsing (M1)

**D24. Printed page numbers are detected, never hardcoded (T, 18 Dec).** Citations use the page number printed on
the page, which is what a banker looks up. The parser finds one document-wide offset when it explains most pages
(Tonbo RHP: printed = PDF − 5) and otherwise reads each page's footer (the policy extract jumps 26 → 38 → 45 → 56).
A single unreadable footer between two known pages is filled in and marked *inferred* (policy p.39).

**D25. OCR'd numbers are accepted only when the document's own arithmetic confirms them (T, 18 Dec).** The price-band
ads have no usable text layer. A single OCR pass misread the offer table (57,282,100 as 67,282,100 and ₹38,092.60 mn
as ₹36,092.60 mn), and higher-resolution re-reads disagreed with each other, so majority voting is unsafe. We gather
candidate readings from several passes and accept only the one combination satisfying the ad's printed identities:
shares × floor price = floor market cap and shares × cap price = cap market cap. A field with no unique consistent
combination keeps its first-pass value at confidence 0.40 (NEEDS_REVIEW). Other OCR fields carry the lowest Tesseract
word confidence of the digits they contain.

**D26. Section map from the RHP's own table of contents (T, 18 Dec).** Each TOC entry's printed page is converted
with the detected offset and verified by finding the title at the top of that page (searching ±4 pages if needed).
Section keys come from `config/rhp_sections.yaml`. SEBI ICDR fixes the chapter structure of Indian offer
documents, so the same keys work for other RHPs. A missing required section is reported as a parsing exception.

**D27. Anchor investor categories come from the issuer's own sub-tables, not name guessing (T, 18 Dec).** The
anchor letter lists all 43 allottees and then separate tables for mutual-fund schemes and life insurers, with
totals. A row is labelled mutual fund or insurer only if it appears in that sub-table; everything else is "other".
Every row is also checked for shares × price = amount.

**D28. Policy clause wording is located by short generic phrases (T, 18 Dec).** Bullets do not survive OCR, so each
clause reference in the public policy config carries a short locator phrase (e.g. "free float"). At run time the
clause sentence is read from the scan into the run folder, shown beside its rule, and never committed.

**D29. Application sizing reference (P, 18 Dec).** VeriNote shows the maximum permissible QIB bid (quantity and
value at the cap price, from the NSE post-anchor page) as a reference for sizing. The proposed application amount
remains a reviewer input.

## Evaluation

**D30. How the answer key was built, and how results are labelled (T, 18 Dec).** The team could not do the manual
verification in time, so Claude did a first pass directly from the source documents (page text read by hand, not
through VeriNote's extractors). It recorded value, printed page, PDF page and a short quote per row, tagged
`verified_by: claude_independent`. A team member then spot-checks the most critical rows against the PDFs. Every
accuracy figure in `eval/results.md` is labelled **"against an AI-verified, human-spot-checked key"**. Risk: the same
model family wrote the pipeline and the key, so a shared misreading would not show up as an error. The human
spot-check and the arithmetic cross-checks inside the documents (identities, totals) are the mitigation.

**D31. Display rounding tolerance of ₹0.01 crore (T, 18 Dec).** The sample truncates when it converts ₹ million
to ₹ crore (e.g. 360.08 mn → 36.00 cr, not 36.01). VeriNote rounds half-up for display only and keeps unrounded
values for every calculation. An extracted value matches the key if it agrees within 0.01 in the key's unit;
calculated metrics must agree within 0.0105 absolute or 1 part in a million.

**D32. PAT margin uses total income, the RHP's certified definition (T, 18 Dec).** The RHP's KPI table defines PAT
margin as PAT ÷ total income, and the sample follows it. EBITDA margin uses revenue from operations, also as the RHP
defines it. Where a ratio has an issuer definition, VeriNote uses it and states the formula next to the number.

**D33. P/E is shown on the issuer's basis and on a computed basis (T, 18 Dec).** Issuer basis: price ÷ reported
diluted EPS (₹8.88), which reproduces the ad's 78.83 / 74.89. Computed basis: price ÷ (PAT ÷ post-issue shares) =
78.81 / 74.87, the basis the sample uses. Both are shown with their formulas; the policy engine uses neither.

**D34. Derived fields are computed in code with lineage (T, 18 Dec).** Values the RHP implies but does not print are
derived after reconciliation, never extracted by guesswork: post-offer promoter holding = promoter + promoter group
pre-offer − shares they offer (8,342,600); locked-in shares as in D4; shareholder reservation = 0 because The Offer
table lists only an employee reservation. Each derived record cites every input and states its formula.

**D35. Data-quality flags found in the RHP are surfaced, not corrected (T, 18 Dec).** Risk factor 3 states the
top ten suppliers were 164.00% of total expenses for one period: impossible as written. VeriNote quotes it with its
page and flags it for the reviewer; it is never used in a calculation.

**D36. How field accuracy is scored (T, 18 Dec).** `./verinote eval` compares reconciled fields with the local
answer key and reports, *against an AI-verified, human-spot-checked key*:
- value fields: exact match within ±0.0105 in the key's unit (D31); critical fields reported separately;
- qualitative fields (strengths, risks, peers, litigation…): found at the key's page (±1) and containing every
  quantity the key quotes; wording is not scored;
- abstention: rows the key marks absent from the sources score only if VeriNote reports them missing;
- internal figures are approved inputs, scored on presence and provenance flags, not as extraction.
Caveats we state with the number: the key and the extractor were produced by the same AI model (shared-blind-spot
risk, D30), and extraction was developed on this same document, so the score is a development-set score until a
human spot-check and a second IPO are run. One key row (locked-in shares) was corrected during M2 when building the
derivation surfaced the AIF lock-in exemption; the change is logged in the key's note column.

**D37. Valuation conventions in the metric registry (T, 19 Dec).** Valuation uses the latest *full* financial year
(FY2026), never the stub quarter: P/E on reported diluted EPS (issuer basis, matches the price-band ad) with the
PAT ÷ post-issue-shares basis shown beside it; EV = market cap + borrowings − cash − fresh-issue proceeds, balance
sheet at 31 Mar 2026; P/B on total equity plus fresh-issue proceeds only. Stub-period growth is NON_COMPARABLE;
stub RoNW is shown not annualised. CAGR is NEG_DENOM when the base year is a loss.

**D38. How the policy engine treats uncertain inputs (T, 19 Dec).** A rule computed from an unapproved input
(sample-derived internal figure, reviewer estimate) keeps its computed status so the reviewer sees the arithmetic,
but carries input flags, and the overall status is BLOCKED_MANUAL_REVIEW until those inputs are approved. A rule
whose internal threshold is not configured is MANUAL_REVIEW. The output always shows the status the issue would
have once unblocked, separately, so the committee sees both.

**D39. Holding and stop-loss rules (T, 19 Dec).** The 1% holding rule is tested on full allotment of the bid (the
worst case); if that breaches, the status is CONDITIONAL with the oversubscription level above which the holding
stays under 1%, plus the result per scenario. The 5% stop-loss is a post-purchase monitoring rule, so it is always
CONDITIONAL before allotment, with trigger prices at the lower band, upper band and anchor price. Consequence:
an issue can reach CONDITIONAL at best, never ALL_CHECKS_PASS, before allotment. We think that is the honest reading.

**D40. "Other conditions" clause mapping corrected (T, 19 Dec).** The extract's "Other conditions" row has five
bullets: track record, legal cases, default, listing, conflict of interest. Attestations now cite the bullet they
test (EQ-ML-OC-1..5). OCR reads "shall" as "shail" on that page, so the listing clause is located by the phrase
"be listed on any registered".

**D41. Reviewer attestation before the UI exists (T, 19 Dec).** `./verinote attest <rule_id> --by NAME --reason
TEXT` records a named confirmation with its evidence, appends an ATTEST event to the hash-chained audit log, and
re-runs the policy step. The Streamlit review screen (M5) calls the same function.

**D42. Scenario statuses (T, 19 Dec).** Besides the single overall status, the policy summary shows the status
the issue would have at each allotment scenario (25×, 50×, 75×, 100× in the demo). Rules with a per-scenario
result (1% holding; limit headroom after expected allotment) use it; every other rule keeps its status. On Tonbo
the holding rule moves from CONDITIONAL to PASS from 25×, leaving only the stop-loss monitoring condition.

**D43. IPO Working design (T, 19 Dec).** Every extracted number sits once on the Inputs sheet with extracted,
override and effective columns; the effective cell is a defined name (`post_issue_shares`, `pat_FY2026`), and
every metric on Working is a live formula over those names. A reviewer's override recalculates the whole workbook
in Excel. Dates are stored as Excel serial numbers with a date format, and constants are written as 10000000, not
1E7, so an independent formula engine can recompute the file. Parity is checked by recalculating the saved
workbook with the `formulas` engine and comparing every formula with the Python Decimal value (tolerance 1e-6
relative): 138/138 on Tonbo. The workbook has not yet been opened in Microsoft Excel on our machines: a teammate
should do that before the demo.

**D44. IC Note guardrail and completeness (T, 19 Dec).** The note is filled by deterministic templates from
verified records, with an inline citation after every fact ([RHP p. 89]; [calc] for computed values). Every
number in the prose must match a value cited in the same section; numbers that are legitimately there without a
field (policy thresholds from the brief, unit definitions, counts, verbatim quotes) are declared per paragraph,
not globally. Completeness = populated sections ÷ the 21 sections that are not committee-only; the
Recommendation and sign-off sections are always blank and reported separately. Tonbo: 21/21, 0 guardrail flags.

**D45. Review actions and versions (T, 19 Dec).** Overrides live in `runs/<case>/overrides.json`, keyed by field and
period. The extracted record is never changed: effective values are the extracted values with overrides layered on
top (status OVERRIDDEN, the extracted value and reason kept in the note). Calculations, policy, the IC Note and
the exception report read effective values; the IPO Working shows extracted, override and effective side by side.
Every override, revert, confirmation and approval appends an audit event and (except approval) creates a new
version, snapshotted under `runs/<case>/versions/vN/` so any two versions can be diffed (fields, metrics, policy,
overall status). A reason of at least a few words and a reviewer name are mandatory. Tables and lists cannot be
overridden in the UI; the reviewer corrects the source rows instead. "Approve" records that a reviewer approved the
draft for the committee; it is not an investment decision.

**D46. Demo mode and screenshot safety (T, 19 Dec).** Masking has two layers so one mistake cannot leak a value:
structural (internal fields, metrics derived from bank figures, limit/holding actuals and internal thresholds,
page images of confidential or licensed documents) and a scrub of every displayed string against the local
denylist. The scrub can over-mask a public number that happens to equal a denylisted one (seen once in the
version-diff screenshot); we accept that. Committed images are allowed only under `docs/screenshots/`, `docs/ppt_pack/` and
`docs/img/`, and the public-safety check OCRs each one against the denylist (verified with a planted term).


**D47. How run time is measured (T, 19 Dec).** Wall-clock time of `./verinote run` on the build laptop (Apple M4,
16 GB). Cold: the OCR cache removed first, so the 13-page policy scan and both ads are OCR'd from scratch. Warm:
OCR cached by file checksum, the normal case when a reviewer re-runs. Reviewer actions are timed through the same
functions the review screen calls. The productivity comparison should add the analyst's review time to VeriNote's
draft time before comparing with the manual baseline.
