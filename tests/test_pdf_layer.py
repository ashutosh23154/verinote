from verinote.parse.pdf import Page, assign_printed_labels, text_quality


def _pages(texts):
    return [Page(i + 1, t, "text_layer") for i, t in enumerate(texts)]


def test_document_offset_detected():
    # Cover pages without numbers, then printed page n on PDF page n + 3.
    texts = ["cover", "toc", "blank"] + [f"body text\n{n}\n" for n in range(1, 11)]
    pages = _pages(texts)
    assert assign_printed_labels(pages) == 3
    assert pages[3].printed_label == "1" and pages[-1].printed_label == "10"
    assert pages[0].printed_label is None


def test_extract_with_gaps_uses_per_page_footers_and_infers_one_gap():
    # A policy extract: printed pages 25, 26, 38, [39 unreadable], 40 with noisy OCR footers.
    texts = ["text\n25] Page . Policy", "text\n26/P age Policy", "text\n38] Page Policy", "no footer", "x\n40|Page"]
    pages = _pages(texts)
    assert assign_printed_labels(pages) is None
    assert [p.printed_label for p in pages] == ["25", "26", "38", "39", "40"]
    assert pages[3].label_inferred and not pages[2].label_inferred


def test_text_quality_flags_unmapped_font_encodings():
    assert text_quality("Revenue from operations 4,690.80") > 0.99
    assert text_quality("\x01\x02\x03\x04ab") < 0.5
