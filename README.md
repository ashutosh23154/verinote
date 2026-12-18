# VeriNote

**Every number traced to its page, every policy rule tested, every decision left to a human.**

VeriNote is a decision-support assistant for a bank's Debt Capital Markets desk appraising an IPO. It reads the
offer document (RHP), anchor filing, exchange pages, price-band ads, rating and the bank's Investment Policy;
extracts facts with page citations; does all arithmetic in deterministic code; tests every policy rule with its
clause; and drafts the IPO Working (Excel), the Investment Committee note (Word), an exception report and a
hash-chained audit trail. **It never recommends an investment decision.** Reference case: Tonbo Imaging India Ltd.

Built by team BaseCase (IIIT Delhi) for AU Small Finance Bank's AUreka hackathon, Theme 2.

> Status: working prototype, end to end on the reference case. Results: [eval/results.md](eval/results.md).

**Quick start:** after [Setup](#setup) and [placing the data](#where-to-place-data-files), run
`./verinote run` (the first-draft IPO Working, IC Note and exception report in about 7 s once OCR is cached),
then `./verinote review --demo`.

## Setup

```bash
brew install tesseract tesseract-lang   # OCR for scanned policy extract and price-band ads (eng + hin)
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
sh scripts/install_hooks.sh            # public-safety pre-commit hook
```

## Where to place data files

The case package is confidential and is **never committed**. Put the organisers' folder under `data/`:

```
data/
└── usecase 2_IPO Working Note/
    ├── 01_Governance/
    ├── 02_Public_Input_Data/
    ├── 03_Redacted_Internal_Data/
    └── 04 Expected Output/
```

Folder names may vary slightly; VeriNote finds them by their `01`–`04` prefixes. Local-only working files
(answer key, approved internal inputs, the public-safety denylist) live in `data/local/`.

## Data safety

- `data/`, `.env`, `runs/` and generated outputs are gitignored.
- `scripts/check_public_safety.py` (run by the pre-commit hook) blocks any commit that contains a path under
  `data/`, a secret, an office/PDF binary not on the allowlist, or any internal bank figure or sample-output
  value listed in the local denylist built by `scripts/build_sensitive_terms.py`.
- Demo mode masks internal bank figures (exposure, net worth, portfolio) in screenshots and published results.

## Running

```bash
./verinote run            # ingest → parse/extract → reconcile → calc → policy → generate (runs/, outputs/: gitignored)
./verinote ingest         # vault manifest only: SHA-256, type, source tier, confidentiality
./verinote parse          # page text + OCR, RHP section map, RHP tables/text/narrative, source candidates
./verinote reconcile      # one value per field and period: hierarchy, conflicts, unit checks, derived fields
./verinote calc           # metric registry in Decimal: valuation, financials, anchor book, allocation, limits
./verinote policy         # every policy rule with clause, threshold, actual, status; overall status
./verinote generate       # IPO Working (.xlsx, live formulas), IC Note (.docx), exception report (.md)
./verinote attest track_record --by "Name" --reason "evidence"   # reviewer confirmation, audited
./verinote eval           # score against the local answer key (needs data/local/answer_key/, never committed)
./verinote review         # reviewer screen at http://localhost:8501 (add --demo to mask internal bank figures)
```

The first run OCRs the scanned policy extract and both price-band ads (about a minute). OCR output is cached by
file checksum, so later runs take a few seconds. `./verinote` sets `PYTHONPATH` itself.

Tests: `.venv/bin/pytest`. Tests that need the confidential case package are skipped automatically when `data/`
is absent.

## Review screen (task 6)

`./verinote review` opens the Streamlit reviewer screen. Every action needs a reviewer name and a reason, is
written to the hash-chained audit log, recomputes metrics and policy tests, and regenerates the IPO Working, IC
Note and exception report as a new version.

| Screen | What the reviewer does |
|---|---|
| Overview | Overall policy status (and status if unblocked), blockers, valuation at the band, allotment scenarios |
| Fields & sources | Every value with status, confidence and exception badges; select one to see its source page with the value boxed; override with a reason, or revert |
| Policy | Every rule with clause, threshold and actual; confirm qualitative conditions with evidence |
| Versions | Who changed what and why; field, metric and policy diff between any two versions; approve a version |
| Audit | The full event log, **Verify chain**, and a tamper test that edits a scratch copy and shows the break |

**Demo mode** (`--demo`, or the sidebar toggle) masks bank-internal figures (exposure, net worth, limits,
allocation, holdings) and hides page images of non-public documents, for screenshots that go into this public
repository. Every image committed under `docs/screenshots/` is OCR-scanned by the public-safety check against the
local denylist.

![Click-to-source](docs/screenshots/02_fields_click_to_source.png)

## Architecture

```mermaid
flowchart LR
    subgraph IN["Inputs (vault, checksummed)"]
        RHP["RHP (554 pp)"]
        EX["NSE pages, anchor letter,<br/>price-band ads (OCR)"]
        POL["Investment Policy scan (OCR),<br/>CME summary, rating"]
    end
    subgraph CORE["Deterministic core (no LLM arithmetic)"]
        P["Parse<br/>text, tables, OCR,<br/>RHP section map"]
        X["Extract<br/>field catalogue,<br/>units from captions"]
        R["Reconcile<br/>source hierarchy,<br/>conflicts → exceptions"]
        C["Calculate<br/>141 metrics in Decimal,<br/>formula + lineage"]
        PO["Policy engine<br/>YAML rules + clauses,<br/>PASS/FAIL/CONDITIONAL/<br/>MANUAL_REVIEW"]
    end
    subgraph OUT["Outputs"]
        XL["IPO Working (.xlsx)<br/>live formulas"]
        IC["IC Note (.docx)<br/>cited, guardrailed"]
        ER["Exception report"]
    end
    subgraph HUM["Human review"]
        UI["Review screen<br/>click-to-source, override,<br/>confirm, approve, diff"]
        AU[("Hash-chained<br/>audit log + versions")]
    end
    IN --> P --> X --> R --> C --> PO --> OUT
    OUT --> UI
    UI -- "override / confirm<br/>(reason required)" --> R
    UI --> AU
    LLM["Optional LLM<br/>(narrative only,<br/>quote-verified)"] -.-> IC
```

Every value is an `ExtractedFieldRecord` (value, unit, period, source file, page, quote, confidence, validation
status). Every metric is a `CalculatedMetricRecord` with its formula and inputs. Every rule is a
`ComplianceTestRecord` with its clause. Every change is an `AuditEvent`. These are the brief's five schemas,
plus helper fields. The LLM is optional: the whole pipeline runs with no API key.

## Results on the reference case

Accuracy is measured against an AI-verified, human-spot-checked key; details and caveats are in
[eval/results.md](eval/results.md).

| Measure | Result |
|---|---|
| Field extraction (value fields / critical) | 122/122 · 38/38 |
| Hand-checked metrics / Excel-vs-Python parity | 32/32 exact · 138/138 formulas |
| Citation coverage | 100% (missing values flagged, never invented) |
| IC note sections populated | 21/21 (+2 committee-only sections left blank) |
| Policy | 7 mandatory checks + 5 limits tested, 9 qualitative conditions routed to reviewers; overall BLOCKED_MANUAL_REVIEW (CONDITIONAL once unblocked) |
| First-draft time | 108.5 s cold (OCR), 6.6 s warm; each reviewer action ≈ 1 s |

## Known limitations

- Developed and measured on one IPO (Tonbo). Generalisation to other RHP layouts has not been measured yet.
- Bank-internal figures (net worth, existing exposures, proposed amount) are not in the case package. They are
  tagged as sample-derived or reviewer estimates, and every limit computed from them is flagged until the bank
  supplies approved figures.
- Six fields are genuinely missing from the package (for example NAV for FY2024/FY2025, subscription data,
  defence-sector exposure, the RBI defaulter list). They are flagged, and two of them block the conclusion.
- OCR of scanned ads is accepted only when the ad's own arithmetic confirms it. An ad without enough figures to
  cross-check would leave those values for review.
- The IPO Working passes an independent formula recalculation but has not yet been opened in Microsoft Excel
  itself.
- The review screen is a single-user prototype: reviewer identity is typed in, not taken from a bank login.
  Production would use SSO and role-based access (see below).

## Deployment, cost and security (how the bank would run it)

**Shape.** A small, mostly batch workload. One IPO note means a few minutes of CPU, mostly OCR. No GPU is
needed, and no LLM is needed.

```mermaid
flowchart LR
    U["DCM analyst<br/>(bank SSO)"] --> ALB["Internal load balancer<br/>(private subnets)"]
    ALB --> UI["Review screen<br/>ECS Fargate service"]
    UI --> Q["Job queue (SQS)"] --> W["Pipeline worker<br/>ECS Fargate task"]
    W --> S3[("S3: documents + outputs<br/>SSE-KMS, versioned")]
    UI --> DB[("RDS PostgreSQL<br/>versions, overrides, audit")]
    DB --> WORM[("S3 Object Lock<br/>daily audit export (WORM)")]
    W -. optional .-> BR["LLM in-region<br/>(e.g. Bedrock), narrative only"]
```

- **Region:** AWS Mumbai (ap-south-1) or Hyderabad (ap-south-2), so data stays in India.
- **Network:** everything in private subnets. VPC endpoints for S3, SQS and the other AWS services; no
  internet egress (market data comes from date-stamped snapshots, never live scraping).
- **Identity:** the bank's SSO (SAML/OIDC) in front of the review screen. Roles: analyst (override, confirm),
  checker (approve), auditor (read-only plus chain verification). The reviewer name in every audit event comes
  from the login.
- **Data protection:** S3 and RDS encrypted with customer-managed KMS keys; bucket versioning; least-privilege
  IAM per task; Secrets Manager for any optional LLM key; CloudTrail and CloudWatch logs.
- **Audit:** the hash chain is kept in PostgreSQL, and a daily export goes to S3 Object Lock in compliance mode,
  so nobody can rewrite history, not even administrators.
- **Scaling:** one Fargate task per IPO job, so many IPOs in a busy week simply run in parallel. Workers scale
  to zero when idle.

**Rough cost** (on-demand list prices, rounded and approximate; check with the AWS Pricing Calculator):

| Item | Assumption | Approx. cost |
|---|---|---|
| Pipeline run per IPO note | Fargate 2 vCPU / 4 GB for ~5 min, including OCR | **< US$0.02** (about ₹1–2) |
| Storage per IPO | ~100 MB of documents and outputs in S3 | < US$0.01 per month |
| Always-on platform | Review service (0.5 vCPU), small PostgreSQL, internal load balancer, VPC endpoints, logs | ≈ US$100–150 per month in total |
| Optional LLM narrative | Only if the bank turns it on; priced per token by the chosen model | Variable; zero by default |

At dozens of IPOs a year, the platform's fixed cost is what counts, and it is small next to the analyst time
saved. The default configuration sends nothing to any third-party AI service.

## Responsible AI and tooling

VeriNote prepares and checks; the Investment Committee decides. It never recommends investing or not investing,
and the recommendation fields are left blank for humans. All arithmetic is done in code, and every material fact
carries its source and page. Missing data is flagged, never invented. Disagreeing sources are never resolved
silently: a reviewer chooses, with a reason. The optional LLM writes narrative only, sees only public material,
and any number it writes that cannot be traced to a cited value is flagged. Bank-internal and licensed data never
leave the bank's environment, and none of it is in this public repository (a pre-commit check enforces this,
including OCR of committed screenshots).

Built with AI-assisted tooling (Claude Code); all code and outputs are reviewed by the team.
