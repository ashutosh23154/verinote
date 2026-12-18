# VeriNote

**Every number traced to its page, every policy rule tested, every decision left to a human.**

VeriNote is a decision-support assistant for a bank's Debt Capital Markets desk appraising an IPO. It reads the
offer document (RHP), anchor filing, exchange pages, price-band ads, rating and the bank's Investment Policy;
extracts facts with page citations; does all arithmetic in deterministic code; tests every policy rule with its
clause; and drafts the IPO Working (Excel), the Investment Committee note (Word), an exception report and a
hash-chained audit trail. **It never recommends an investment decision.** Reference case: Tonbo Imaging India Ltd.

Built by team BaseCase (IIIT Delhi) for AU Small Finance Bank's AUreka hackathon, Theme 2.

> Status: prototype under construction (milestone M0: foundations). Sections marked *TBD* are filled as
> milestones land.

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

## Architecture, sample run, results, limitations

*TBD (M6).*

## Responsible AI and tooling

VeriNote prepares and checks; the Investment Committee decides. It never recommends investing or not investing,
and the recommendation fields are left blank for humans. All arithmetic is done in code, and every material fact
carries its source and page.

Built with AI-assisted tooling (Claude Code); all code and outputs are reviewed by the team.
