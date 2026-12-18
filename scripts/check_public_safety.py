#!/usr/bin/env python3
"""Block commits that could leak confidential or licensed material.

The repository will be public. This check scans every file git would track
(or, with --staged, every staged file) and fails if it finds:

1. a path under data/, a .env file, or an office/PDF binary outside the allowlist;
2. a likely API key or secret;
3. any term from the local denylist ``data/local/sensitive_terms.txt``. That file
   is built by ``scripts/build_sensitive_terms.py`` from the internal inputs and
   the sample outputs, lives only under the gitignored data/ folder, and so never
   reaches the repo itself.

Usage:
    python scripts/check_public_safety.py            # all tracked + untracked-not-ignored files
    python scripts/check_public_safety.py --staged   # staged files only (pre-commit hook)
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DENYLIST = REPO / "data" / "local" / "sensitive_terms.txt"

BINARY_ALLOW = {
    # Our own team documents, safe to publish.
    "docs/VeriNote_idea_deck.pdf",
    "docs/IPO_Final_Project_Report.pdf",
}
BINARY_SUFFIXES = {".pdf", ".xlsx", ".xlsm", ".xls", ".docx", ".doc", ".pptx", ".ppt"}
FORBIDDEN_PREFIXES = ("data/", "runs/", "outputs/", "eval/private/")
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),  # OpenAI / Anthropic style keys
    re.compile(r"AKIA[0-9A-Z]{16}"),  # AWS access key id
    re.compile(r"ghp_[A-Za-z0-9]{30,}"),  # GitHub token
    re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]
SKIP_SELF: set[str] = set()  # the checker scans itself too: its examples are made-up numbers


def candidate_files(staged: bool) -> list[str]:
    if staged:
        cmd = ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"]
    else:
        cmd = ["git", "ls-files", "--cached", "--others", "--exclude-standard"]
    out = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line.strip()]


def load_denylist() -> list[str]:
    if not DENYLIST.exists():
        return []
    terms = []
    for line in DENYLIST.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            terms.append(line)
    return terms


def normalise(text: str) -> str:
    """Lower-case, drop thousands separators and collapse whitespace so 12,345.67 == 12345.67."""
    text = text.lower()
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    return re.sub(r"\s+", " ", text)


def term_regex(term: str) -> re.Pattern[str]:
    t = normalise(term)
    if re.fullmatch(r"[\d.]+", t):
        # Whole-number match: 314.15 must not match 1314.155.
        return re.compile(rf"(?<![\d.]){re.escape(t)}(?![\d])")
    return re.compile(re.escape(t))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true", help="check staged files only")
    args = parser.parse_args()

    files = candidate_files(args.staged)
    terms = load_denylist()
    patterns = [(t, term_regex(t)) for t in terms]
    problems: list[str] = []

    for rel in files:
        is_env = Path(rel).name.startswith(".env") and Path(rel).name != ".env.example"
        if rel.startswith(FORBIDDEN_PREFIXES) or is_env:
            problems.append(f"{rel}: forbidden path (confidential area)")
            continue
        path = REPO / rel
        if not path.is_file():
            continue
        if path.suffix.lower() in BINARY_SUFFIXES:
            if rel not in BINARY_ALLOW:
                problems.append(f"{rel}: office/PDF binary not on the allowlist")
            continue
        if rel in SKIP_SELF:
            continue
        try:
            raw = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for pat in SECRET_PATTERNS:
            if pat.search(raw):
                problems.append(f"{rel}: looks like a secret ({pat.pattern[:20]}...)")
        norm = normalise(raw)
        for term, rx in patterns:
            if rx.search(norm):
                # Do not echo the term itself: the output may land in a CI log.
                problems.append(f"{rel}: contains a denylisted internal/sample value (term #{terms.index(term) + 1})")

    if not DENYLIST.exists():
        print("WARNING: no local denylist found; run scripts/build_sensitive_terms.py (needs data/).")

    if problems:
        print("PUBLIC-SAFETY CHECK FAILED:")
        for p in problems:
            print("  -", p)
        return 1
    print(f"Public-safety check passed ({len(files)} files, {len(terms)} denylisted terms).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
