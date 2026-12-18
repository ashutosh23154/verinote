import pytest

from verinote import paths

needs_data = pytest.mark.skipif(not paths.DATA_DIR.exists(), reason="case package not present under data/")


@needs_data
def test_case_package_located():
    root = paths.case_root()
    for kind in ["governance", "public_inputs", "internal_inputs", "expected_output"]:
        assert paths.package_folder(kind).parent == root


@needs_data
@pytest.mark.parametrize("kind,keywords,suffix", [
    ("public_inputs", ("RHP",), ".pdf"),
    ("public_inputs", ("Anchor Intimation",), ".pdf"),
    ("public_inputs", ("POSTANCHOR",), ".pdf"),
    ("public_inputs", ("Issue Information",), ".pdf"),
    ("public_inputs", ("Rating",), ".pdf"),
    ("public_inputs", ("FE",), ".pdf"),
    ("public_inputs", ("Jansatta",), ".pdf"),
    ("internal_inputs", ("Equity_Investments",), ".pdf"),
    ("internal_inputs", ("Capital Market Exposure",), ".pptx"),
])
def test_every_input_file_found(kind, keywords, suffix):
    assert paths.find_file(kind, *keywords, suffix=suffix).exists()
