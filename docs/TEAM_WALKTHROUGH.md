# VeriNote: team walkthrough for the jury Q&A

Read this before the demo. It explains, in plain language, what VeriNote does with the Tonbo documents, why each
result comes out the way it does, and how to answer the hard questions. Every Tonbo number here is public (RHP,
NSE pages, price-band ads, anchor letter). Bank-internal figures are never written in this repository; when you
need them in the demo, they come from the local run folder.

---

## 1. The pipeline in one minute

```
ingest → parse → extract → reconcile → calculate → policy → generate → review
```

| Step | What happens | Why a banker cares |
|---|---|---|
| **Ingest** | Every source file gets a SHA-256 fingerprint, a type, a source tier and a confidentiality tag. If a file changes later, the run refuses it. | We can prove which document every number came from. |
| **Parse** | Text from digital PDFs; OCR (English and Hindi) for scans: the policy extract and the two newspaper ads. The RHP's table of contents becomes a section map. Printed page numbers are detected (RHP printed page = PDF page − 5). | Citations use the page number a human sees on the paper. |
| **Extract** | A table reader rebuilds RHP tables from word positions; section-scoped patterns read the offer structure, shareholding, lock-in, directors, litigation and dates; bold headings give strengths, strategies and risks. Each value keeps its file, page, verbatim quote, box on the page, unit, period and confidence. | "Cite or abstain": nothing without a source. |
| **Reconcile** | All candidates for the same field are compared. The highest source tier wins **only when the sources agree**; disagreement becomes an exception for a human. Missing fields are flagged, never filled in. | No silent choices between sources. |
| **Calculate** | 141 metric values in Python `Decimal` on unrounded inputs: valuation at the lower band, upper band and anchor price, financial ratios, anchor concentration, allotment scenarios, limits and headroom. Every result lists its inputs and their record IDs. | No AI arithmetic; every number can be traced. |
| **Policy** | Each rule in the Investment Policy is code with its clause reference. Result: PASS / FAIL / CONDITIONAL / MANUAL_REVIEW, then an overall status. | The jury sees the clause behind every status. |
| **Generate** | The Excel IPO Working with live formulas, the IC Note with inline citations, and an exception report. | The analyst's first draft, in the formats they already use. |
| **Review** | The reviewer corrects a value with a reason, confirms qualitative conditions, approves and regenerates. Every action goes into a hash-chained audit log. | The human decides; the system records. |

**Source tiers** (lower wins, but only if values agree): 1 RHP → 2 exchange / issuer / ads → 3 anchor filing →
4 policy and approved internal inputs → 5 rating and dated snapshots → 6 previous notes (never evidence).
The sample IPO Working and IC Note are used only for format and as our answer key, never as a source.

## 2. Why each rule gets its status on Tonbo

| Rule | Tonbo result | Status | The reasoning, in one breath |
|---|---|---|---|
| Rating ≥ BBB− with Stable outlook | Crisil BBB+ / Stable (14 Aug 2026) | **PASS, with a note** | BBB+ is two notches above BBB−. But Crisil rated Tonbo's **bank loan facilities**, not the issuer itself. Team decision D1: we accept it and show that basis on screen. One setting switches it to MANUAL_REVIEW. |
| Post-issue market cap ≥ ₹2,000 cr | ₹3,809.26 cr (lower band) / ₹4,009.75 cr (upper band) | **PASS** | 57,282,100 post-issue shares × price ÷ 10⁷. It is an offer for sale only, so the share count does not change. The market cap would only fall below ₹2,000 cr at ₹349.15 a share. |
| Profitable in each of the last 3 years | PAT FY24 ₹68.54 cr, FY25 ₹72.76 cr, FY26 ₹50.88 cr | **PASS, with a note** | All three full years are profitable (restated consolidated, RHP p.89). The quarter to June 2026 shows a ₹17.74 cr loss: the rule tests full years, so it is a note, not a failure. Expect a question on it. |
| Free float ≥ 10% | 21.25% primary; 14.88% conservative | **PASS** | The policy (p.40) excludes promoter holdings and locked-in shares. Every pre-offer share that is not sold is either promoter-held or locked in for six months (RHP p.121), so free float = shares offered ÷ post-issue shares = 12,174,046 ÷ 57,282,100. Conservative: also remove the 3,648,013 anchor shares (30/90-day lock-in). Information only: two AIFs are exempt from the lock-in; counting them gives 26.56%. |
| Bank holding < 1% | Depends on the bank's application size | **CONDITIONAL** (full allotment); **PASS** at 25× and above | Tested on the worst case: the whole bid allotted. If that crosses 1%, the status is CONDITIONAL and the note gives the oversubscription level that keeps the bank under 1%. The scenario table shows the result at each level. |
| Industry/group allotment ≤ ₹50 cr | Existing defence exposure not in the package | **MANUAL_REVIEW** | We refuse to guess. A reviewer can enter an estimate, which is labelled REVIEWER_ESTIMATE everywhere it is used. |
| 5% stop-loss | Trigger ₹631.75 (lower band) / ₹665.00 (upper band) | **CONDITIONAL** | It is a rule for after purchase. It cannot pass before allotment, so we give the trigger prices to monitor (D39). |
| Internal IPO limits, RBI limits | Computed from the bank's figures | **PASS, flagged** | The arithmetic is shown, but the bank figures in the package are sample-derived and unapproved, so these rules are flagged and keep the overall status blocked. |
| 9 qualitative conditions (track record, litigation, no default, listing, conflict of interest, takeover code, Banking Regulation Act, RBI defaulter list, policy version) | Evidence shown, e.g. incorporated 18 Dec 2003; litigation table | **Pending** | A named reviewer must confirm each one with a reason. That confirmation is the demo's "confirm" step. |

**Overall: BLOCKED_MANUAL_REVIEW.** The screen also shows "CONDITIONAL if unblocked", and the scenario table shows
what changes at 25×, 50×, 75× and 100× oversubscription. The order of severity is BLOCKED_MANUAL_REVIEW >
POLICY_BREACH > CONDITIONAL > ALL_CHECKS_PASS. Before allotment the best possible result is CONDITIONAL, because
of the stop-loss rule.

## 3. How we prevent unit errors

RHP tables switch between ₹ million, lakh and crore. This is the most common source of silent mistakes.

1. **The unit comes only from the table caption** ("in ₹ million, unless otherwise stated") or the row's own unit
   label, never from how big a number looks.
2. **Each value keeps both forms:** the raw printed text ("3,626.48", caption ₹ million) and the canonical value in
   ₹ crore (362.648). Both are visible in the review screen.
3. **Cross-source comparison checks the size of the gap.** If two sources differ by a factor of 10, 100, 1,000,
   10⁵ or 10⁷, VeriNote raises a UNIT_MISMATCH exception that blocks the conclusion, instead of treating it as a
   normal conflict.
4. **Numbers are compared at the precision they were printed with.** 665 and 665.00 agree; 78.83 and 78.81 do not.
5. **Identity checks catch what slips through:** assets = equity + liabilities in all four periods; the category
   split adds up to the shares offered; the anchor investor list adds up to the anchor total; computed EPS
   matches reported EPS. All pass on Tonbo.
6. **OCR numbers must prove themselves.** In the newspaper ads, a misread digit (57,282,100 read as 67,282,100)
   is rejected unless shares × price equals the market cap printed in the same ad.

## 4. Conflicts and overrides

- **Conflict:** two reliable sources disagree on a value. VeriNote shows the higher-tier value *provisionally*,
  marks it CONFLICT, and lists every candidate with its page and quote. The reviewer picks one and must give a
  reason. Low-confidence OCR that disagrees is shown but never counted as evidence.
- **Missing:** a field no source provides is flagged, as critical or non-critical. A critical gap blocks the
  overall conclusion.
- **Override:** the reviewer changes a value and gives a reason. The original extracted value is never changed;
  the override sits in its own column. Excel shows *extracted*, *override* and *effective* side by side, and every
  formula reads the effective value. Downstream metrics, policy results and the memo regenerate as a new version.
- **Audit:** every override, conflict resolution, confirmation and approval is an event with actor, timestamp,
  before value, after value, reason and version. Each event stores the hash of the previous one, so editing or
  deleting any past event breaks the chain, and the check reports it.

## 5. The ten toughest questions, with short answers

**1. "How do I know a number is right without trusting your AI?"**
Click it. Every value opens the RHP page with the quote highlighted. All arithmetic is plain Python on those
values, and the Excel recomputes it with live formulas. We test that Python and Excel agree on every metric.

**2. "Your accuracy is 100%. That sounds too good."**
It is measured against an answer key that we built by reading the sources directly, and that a team member
spot-checks. It is a development score on the one IPO we had. The real test is a second IPO, and we say so on
the results slide. What we do guarantee by design: no number without a citation, and no silent choice between
sources.

**3. "What happens when the AI is wrong?"**
The deterministic pipeline runs without any AI; the optional language model only drafts narrative text. Any
number in that text that does not match a verified value is flagged. A wrong extraction shows up as a failed
identity check, a cross-source conflict or a reviewer override, and the override is audited.

**4. "Why is the overall status 'blocked' if everything passes?"**
Because some conditions need human judgment (litigation, conflict of interest, policy version), and some bank
figures in the package are unapproved. We never turn uncertainty into a PASS. Once a reviewer confirms each
item, the status moves on.

**5. "The rating is a bank-loan rating, not an issuer rating. Is that a pass?"**
That is a judgment call, so we made it visible: PASS with the basis shown, and one setting switches it to
manual review if the committee prefers.

**6. "Tonbo lost money last quarter. Why does the profitability check pass?"**
The policy tests the preceding three financial years, and all three were profitable. The June-quarter loss is
shown next to the result so the committee can weigh it. We report; we don't decide.

**7. "How did you calculate free float, and why not the ~85% public shareholding?"**
The policy excludes promoter holdings and locked-in shares. Pre-IPO investors are "public" on paper but locked
in for six months, so counting them would overstate the free float. Ours is 21.25%, and 14.88% if anchor shares
are also excluded. It passes either way.

**8. "Where do your market data and the grey-market premium come from?"**
Only from the date-stamped snapshots in the package: no live scraping. The package has no grey-market snapshot,
so that figure is marked unverified, carries a non-reliance caveat, and never feeds a policy test.

**9. "Is our internal data safe? Can this run inside the bank?"**
The confidential files never leave the machine and are never committed to the repository; a safety check scans
every commit for internal values before anything is pushed. The pipeline runs with no API key at all, so it
can run on-premise. The optional language model sees only public documents. The design is containerisable,
and the per-IPO cost is minutes of CPU.

**10. "Does this replace the analyst?"**
No. It produces the first draft and the evidence trail, flags what needs judgment, and records every human
decision. Recommendation fields are left blank: the Investment Committee decides.

## 6. Demo script (about four minutes)

1. `./verinote run`: show the run summary (fields, exceptions, metrics, policy status).
2. Open the IPO Working: click market cap and show its formula and the cited RHP page.
3. Policy sheet: show the free-float clause (p.40) and the 21.25% / 14.88% bases.
4. Override one value with a reason, regenerate, and show the Excel, the memo and the audit entry update.
5. Confirm one qualitative condition (`attest`) and show the overall status and audit chain.
6. Results slide: field accuracy, numerical parity, citation coverage, section completeness, run time.
