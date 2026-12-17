"""End-to-end pipeline tests: DOCX target + PDF source fixtures."""
from pathlib import Path

import pytest

from QualityReviewAgent.engine.pipeline.analyze_service import AnalyzeService
from QualityReviewAgent.engine.pipeline.schemas import (
    AnalyzeTablesRequest,
    FindingCategory,
    Severity,
    TablePayload,
)

from conftest import TARGET_CLEAN, TARGET_WITH_ERRORS, make_csr_docx


def service_for(source_dir: Path, root: Path) -> AnalyzeService:
    return AnalyzeService(source_dirs=[source_dir], project_root=root)


def test_full_docx_pipeline_finds_planted_errors(tmp_path, source_pdf):
    docx_path = make_csr_docx(tmp_path / "csr.docx", TARGET_WITH_ERRORS)
    svc = service_for(source_pdf.parent, tmp_path)

    result = svc.analyze_docx(docx_path)

    assert result.status == "completed"
    assert result.summary.objects_discovered == 1
    assert result.summary.sources_resolved == 1
    assert result.summary.sources_unresolved == 0

    obj = result.objects[0]
    assert obj.object_id == "table-1"
    assert obj.source_references == ["Table 15.8.3.1"]
    assert obj.resolved

    cats = [f.category for f in result.findings]
    # planted: 27.5 vs 27.0 and 9 vs 8 -> numeric; 60% vs 60.0% -> precision
    assert cats.count(FindingCategory.NUMERIC_MISMATCH) == 2
    assert FindingCategory.PRECISION_MISMATCH in cats

    # every finding carries a unique id and traceable values
    ids = [f.finding_id for f in result.findings]
    assert len(ids) == len(set(ids))
    numeric = next(f for f in result.findings if f.category == FindingCategory.NUMERIC_MISMATCH)
    assert numeric.target_value_original and numeric.source_value_original
    assert numeric.target_location.table_index == 0
    assert numeric.source_location.description == source_pdf.name
    assert result.summary.cells_compared > 0


def test_clean_document_yields_no_mismatch_findings(tmp_path, source_pdf):
    docx_path = make_csr_docx(tmp_path / "csr.docx", TARGET_CLEAN)
    svc = service_for(source_pdf.parent, tmp_path)

    result = svc.analyze_docx(docx_path)

    mismatch_cats = {
        FindingCategory.NUMERIC_MISMATCH,
        FindingCategory.PERCENTAGE_MISMATCH,
        FindingCategory.PRECISION_MISMATCH,
        FindingCategory.SAMPLE_SIZE_MISMATCH,
        FindingCategory.MISSING_VALUE,
    }
    assert not [f for f in result.findings if f.category in mismatch_cats]


def test_unresolved_source_reported_not_silent(tmp_path):
    empty_sources = tmp_path / "sources"
    empty_sources.mkdir()
    docx_path = make_csr_docx(tmp_path / "csr.docx", TARGET_CLEAN)
    svc = service_for(empty_sources, tmp_path)

    result = svc.analyze_docx(docx_path)

    assert result.summary.sources_unresolved == 1
    assert result.source_map[0].resolved is False
    assert result.source_map[0].reference == "Table 15.8.3.1"
    unresolved = [f for f in result.findings if f.category == FindingCategory.SOURCE_RESOLUTION]
    assert len(unresolved) == 1
    assert unresolved[0].severity == Severity.ERROR


def test_missing_source_reference_is_a_finding(tmp_path, source_pdf):
    docx_path = make_csr_docx(tmp_path / "csr.docx", TARGET_CLEAN, source_line="")
    svc = service_for(source_pdf.parent, tmp_path)

    result = svc.analyze_docx(docx_path)

    findings = [f for f in result.findings if f.category == FindingCategory.SOURCE_RESOLUTION]
    assert len(findings) == 1
    assert "No 'Source:'" in findings[0].message


def test_extraction_failure_is_a_finding(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "Table 15.8.3.1.pdf").write_bytes(b"this is not a real pdf")
    docx_path = make_csr_docx(tmp_path / "csr.docx", TARGET_CLEAN)
    svc = service_for(sources, tmp_path)

    result = svc.analyze_docx(docx_path)

    assert result.status == "completed"  # extraction failure must not crash analysis
    failures = [f for f in result.findings if f.category == FindingCategory.EXTRACTION]
    assert len(failures) == 1
    assert failures[0].severity == Severity.ERROR


def test_analyze_tables_addin_payload(tmp_path, source_pdf):
    svc = service_for(source_pdf.parent, tmp_path)
    request = AnalyzeTablesRequest(tables=[
        TablePayload(
            tableIndex=0,
            values=TARGET_WITH_ERRORS,
            sourceLine="Source: Table 15.8.3.1",
        ),
    ])

    result = svc.analyze_tables(request)

    assert result.summary.sources_resolved == 1
    numeric = [f for f in result.findings if f.category == FindingCategory.NUMERIC_MISMATCH]
    assert len(numeric) == 2
    # Word coordinates: row index includes the header row
    f = next(f for f in numeric if f.target_value_original == "27.5 (2.4)")
    assert (f.target_location.table_index, f.target_location.row, f.target_location.col) == (0, 3, 1)


def test_debug_mode_exposes_intermediates(tmp_path, source_pdf):
    docx_path = make_csr_docx(tmp_path / "csr.docx", TARGET_CLEAN)
    svc = service_for(source_pdf.parent, tmp_path)

    result = svc.analyze_docx(docx_path, debug=True)

    assert result.debug is not None
    assert result.debug["objects"][0]["source_line_text"] == "Source: Table 15.8.3.1"
    assert "Table 15.8.3.1.pdf" in result.debug["extractions"]
    assert result.debug["extractions"]["Table 15.8.3.1.pdf"]["grids"][0][0][1] == "Drug A (N=20)"


@pytest.mark.parametrize(("citation", "duplicate"), [("Table 15.8.3.1", True), ("Table 15.8.3", False)])
def test_uncertain_sources_are_not_compared(tmp_path, source_pdf, monkeypatch, citation, duplicate):
    if duplicate:
        source_pdf.with_name("Table 15.8.3.1 revised.pdf").write_bytes(source_pdf.read_bytes())
    monkeypatch.setenv("AI_LAYER_ENABLED", "false")
    monkeypatch.setattr(AnalyzeService, "_extract_cached", lambda *args: pytest.fail("Uncertain source was extracted"))
    service = service_for(source_pdf.parent, tmp_path)
    result = service.analyze_tables(AnalyzeTablesRequest(tables=[TablePayload(
        tableIndex=0, values=TARGET_CLEAN, sourceLine=f"Source: {citation}",
    )]))

    assert result.summary.sources_resolved == 0
    assert result.summary.sources_unresolved == 1
    assert result.objects[0].resolved is False
    assert result.source_map[0].resolved is False
    assert result.source_map[0].file_name is None
    assert result.source_map[0].candidate_files
    assert len(result.findings) == 1
    assert result.findings[0].category == FindingCategory.SOURCE_RESOLUTION
    assert "not verified" in result.findings[0].message


def test_flat_pdf_content_never_counts_as_verified_cells(tmp_path, source_pdf, monkeypatch):
    from QualityReviewAgent.engine.pipeline.pdf_extractor import ContentItem, ExtractedSource

    extracted = ExtractedSource(file_path=source_pdf, content=[ContentItem(text="20", item_type="number")])
    monkeypatch.setattr(AnalyzeService, "_extract_cached", lambda *args: extracted)
    result = service_for(source_pdf.parent, tmp_path).analyze_tables(AnalyzeTablesRequest(tables=[TablePayload(
        tableIndex=0, values=TARGET_CLEAN, sourceLine="Source: Table 15.8.3.1",
    )]))
    assert result.objects[0].resolved is True
    assert result.objects[0].comparison_status == "unverified"
    assert result.summary.cells_compared == 0
    assert result.summary.objects_unverified == 1
    assert result.findings[0].category == FindingCategory.EXTRACTION
