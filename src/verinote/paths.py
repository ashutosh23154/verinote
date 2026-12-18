"""Locations of the case package and local-only working folders.

The data package lives under ``data/`` (gitignored). Folder names in the
organisers' package vary slightly, so we locate sub-folders by prefix rather
than by exact name.
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
DATA_DIR = Path(os.environ.get("VERINOTE_DATA_DIR", REPO_ROOT / "data"))
RUNS_DIR = Path(os.environ.get("VERINOTE_RUNS_DIR", REPO_ROOT / "runs"))

# Local-only folder for files derived from confidential inputs
# (answer key, approved internal inputs, sensitive-term denylist).
LOCAL_DIR = DATA_DIR / "local"

_PACKAGE_FOLDERS = {
    "governance": "01",
    "public_inputs": "02",
    "internal_inputs": "03",
    "expected_output": "04",
}


def case_root() -> Path:
    """Return the folder that holds the 01_/02_/03_/04 sub-folders."""
    if not DATA_DIR.exists():
        raise FileNotFoundError(
            f"Data folder not found at {DATA_DIR}. See README: 'Where to place data files'."
        )
    for candidate in [DATA_DIR, *sorted(p for p in DATA_DIR.iterdir() if p.is_dir())]:
        names = [p.name for p in candidate.iterdir() if p.is_dir()]
        if any(n.startswith("02") for n in names) and any(n.startswith("01") for n in names):
            return candidate
    raise FileNotFoundError(f"No case package (01_/02_/03_/04 folders) found under {DATA_DIR}")


def package_folder(kind: str) -> Path:
    """Return a package sub-folder by kind: governance, public_inputs, internal_inputs, expected_output."""
    prefix = _PACKAGE_FOLDERS[kind]
    root = case_root()
    for p in sorted(root.iterdir()):
        if p.is_dir() and p.name.startswith(prefix):
            return p
    raise FileNotFoundError(f"No folder starting with {prefix!r} under {root}")


def find_file(kind: str, *keywords: str, suffix: str | None = None) -> Path:
    """Find exactly one file in a package folder whose name contains all keywords (case-insensitive)."""
    folder = package_folder(kind)
    hits = [
        p
        for p in folder.iterdir()
        if p.is_file()
        and all(k.lower() in p.name.lower() for k in keywords)
        and (suffix is None or p.suffix.lower() == suffix.lower())
    ]
    if len(hits) != 1:
        raise FileNotFoundError(
            f"Expected one file in {folder.name} matching {keywords} {suffix or ''}, found {len(hits)}: "
            f"{[h.name for h in hits]}"
        )
    return hits[0]
