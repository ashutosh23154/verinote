"""Guards for the public repository: confidential material must never be committable."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_public_safety", REPO / "scripts" / "check_public_safety.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("path", [
    "data/anything.pdf",
    "data/local/approved_inputs.yaml",
    "data/local/answer_key/tonbo_answer_key.xlsx",
    ".env",
    "runs/tonbo/ipo_working.xlsx",
    "outputs/ic_note.docx",
    "docs/UC2_IPO_Note_and_Investment_Working_Automation23bab5d.pdf",
])
def test_confidential_paths_are_ignored(path):
    r = subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO, check=False)
    assert r.returncode == 0, f"{path} is NOT gitignored"


def test_example_files_are_not_ignored():
    r = subprocess.run(["git", "check-ignore", "-q", "config/approved_inputs.example.yaml"], cwd=REPO, check=False)
    assert r.returncode == 1


def test_number_matching_is_whole_number():
    chk = _load_checker()
    # Made-up numbers: real internal figures must never appear in the repo, not even in tests.
    rx = chk.term_regex("314.15")
    assert rx.search(chk.normalise("exposure 314.15 crore"))
    assert not rx.search(chk.normalise("1314.159"))
    assert chk.term_regex("27182.81").search(chk.normalise("27,182.81"))  # thousands separators ignored


def test_text_matching_is_case_and_space_insensitive():
    chk = _load_checker()
    assert chk.term_regex("Some  Portfolio Name").search(chk.normalise("some portfolio   NAME ltd"))


def test_repository_passes_public_safety_check():
    r = subprocess.run([sys.executable, "scripts/check_public_safety.py"], cwd=REPO, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr


def test_checker_blocks_a_planted_denylisted_value(tmp_path):
    denylist = REPO / "data" / "local" / "sensitive_terms.txt"
    if not denylist.exists():
        pytest.skip("local denylist not built (needs data/)")
    term = next(l.strip() for l in denylist.read_text().splitlines() if l.strip() and not l.startswith("#"))
    planted = REPO / "tests" / "_planted_leak.txt"
    planted.write_text(f"oops {term}\n")
    try:
        r = subprocess.run([sys.executable, "scripts/check_public_safety.py"], cwd=REPO, capture_output=True,
                           text=True, check=False)
        assert r.returncode == 1
        assert term not in r.stdout  # the checker must not echo the secret value
    finally:
        planted.unlink()
