import hashlib

import fitz
import pytest

from QualityReviewAgent.engine.pipeline.pdf_extractor import extract_pdf_evidence


def test_source_evidence_keeps_original_text_page_and_stable_span_ids(source_pdf, monkeypatch):
    monkeypatch.setattr("QualityReviewAgent.engine.pipeline.grid_reconstructor.reconstruct_grid",
                        lambda *_args: pytest.fail("Grid reconstruction must not gate AI evidence"))
    before = source_pdf.read_bytes()
    first = extract_pdf_evidence(source_pdf)
    second = extract_pdf_evidence(source_pdf)
    assert first.content_hash == hashlib.sha256(before).hexdigest()
    assert first == second
    assert first.pages[0].page_index == 0
    assert first.pages[0].page_number == 1
    assert any("27.0 (2.4)" in span.text for span in first.pages[0].spans)
    assert all(span.bbox == span.display_bbox for span in first.pages[0].spans)
    assert source_pdf.read_bytes() == before


def test_multipage_headers_and_footnotes_are_preserved(tmp_path):
    path = tmp_path / "continued.pdf"
    with fitz.open() as document:
        for page_number in range(3):
            page = document.new_page()
            page.insert_text((40, 60), "Table 1 - Drug A (N=20)")
            page.insert_text((40, 100), f"Continued row {page_number}")
            page.insert_text((40, 700), f"Note on page {page_number + 1}")
        document.save(path)
    evidence = extract_pdf_evidence(path)
    assert len(evidence.pages) == 3
    for page in evidence.pages:
        assert any("Drug A (N=20)" in span.text for span in page.spans)
        assert any(f"Note on page {page.page_number}" in span.text for span in page.spans)
    identifiers = [span.span_id for page in evidence.pages for span in page.spans]
    assert len(identifiers) == len(set(identifiers))


def test_rotated_cropped_page_coordinates_round_trip(tmp_path):
    path = tmp_path / "rotated.pdf"
    with fitz.open() as document:
        page = document.new_page(width=600, height=800)
        page.insert_text((100, 150), "Drug A 27.0")
        page.set_cropbox(fitz.Rect(50, 50, 550, 750))
        page.set_rotation(90)
        document.save(path)
    page = extract_pdf_evidence(path).pages[0]
    assert page.rotation == 90
    assert page.width == 700
    assert page.height == 500
    span = page.spans[0]
    restored = fitz.Rect(span.display_bbox) * ~fitz.Matrix(*page.rotation_matrix)
    assert tuple(restored) == pytest.approx(span.bbox, abs=0.0001)
    assert 0 <= span.display_bbox[0] < span.display_bbox[2] <= page.width
    assert 0 <= span.display_bbox[1] < span.display_bbox[3] <= page.height


def test_empty_pdf_page_remains_explicitly_unverified(tmp_path):
    path = tmp_path / "unreadable.pdf"
    with fitz.open() as document:
        document.new_page()
        document.save(path)
    page = extract_pdf_evidence(path).pages[0]
    assert page.status == "unverified"
    assert page.reason == "no_extractable_text"
    assert page.spans == []


def test_non_pdf_source_does_not_enter_ai_evidence(tmp_path):
    with pytest.raises(ValueError, match="PDF"):
        extract_pdf_evidence(tmp_path / "source.rtf")