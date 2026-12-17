import asyncio
import json

import pytest

from QualityReviewAgent.engine.pipeline.ai_review_service import (
    AIComparison, AIReviewService, SourceMapping, SourceSelection, comparison_prompt,
    mapping_catalogs, mapping_prompt, merge_mappings, parse_response, review_groups, validate_comparison, validate_mapping,
)
from QualityReviewAgent.engine.pipeline.copilot_client import StructuredResponse
from QualityReviewAgent.engine.pipeline.pdf_extractor import extract_pdf_evidence
from QualityReviewAgent.engine.pipeline.word_snapshot import prepare_word_snapshot
from test_word_snapshot import capture, paragraph


@pytest.fixture
def ai_case(source_pdf):
    table = f'<w:tbl><w:tr><w:tc>{paragraph("27.5 (2.4)")}</w:tc></w:tr></w:tbl>'
    snapshot = prepare_word_snapshot(capture(table, ["27.5 (2.4)"], ["27.5 (2.4)"]))
    source = extract_pdf_evidence(source_pdf)
    group = review_groups(snapshot)[0]
    mapping = SourceMapping(schema_version=1, status="matched", explanation="Same statistic and population",
                            selections=[SourceSelection(asset_id=source.asset_id, page_indices=[0])])
    _prompt, spans = comparison_prompt(group, mapping, [source])
    span = next(span for span in spans.values() if "27.0 (2.4)" in span["text"])
    quote = {"span_id": span["span_id"], "quote": "27.0 (2.4)"}
    result = {"schema_version": 1, "assessments": [
        {"unit_id": unit.unit_id, "status": "finding" if unit.kind == "cell" else "assessed",
         "reason": "Synthetic mean comparison", "source_evidence": [quote]} for unit in group["units"]
    ], "findings": [{"target_id": group["units"][1].unit_id, "target_quote": "27.5 (2.4)",
                     "source_evidence": [quote], "category": "numeric_mismatch", "severity": "error",
                     "message": "Mean differs", "explanation": "The stated mean differs from the cited source."}]}
    return snapshot, source, group, mapping, spans, result


def test_ai_discovers_grounded_finding_without_any_deterministic_comparator(ai_case, monkeypatch):
    monkeypatch.setattr("QualityReviewAgent.engine.pipeline.diff_engine.diff_grids",
                        lambda *_args, **_kwargs: pytest.fail("Legacy comparator invoked"))
    snapshot, source, group, mapping, spans, result = ai_case
    prompts = []

    async def send(prompt):
        prompts.append(prompt)
        return StructuredResponse("model", mapping.model_dump_json() if len(prompts) == 1 else json.dumps(result))

    response = asyncio.run(AIReviewService(snapshot.model_dump(), [source.model_dump()]).review_group(group, send))
    assert response["status"] == "completed"
    assert response["findings"][0]["target_quote"] == "27.5 (2.4)"
    assert response["findings"][0]["source_evidence"][0]["page_number"] == 1
    assert response["findings"][0]["anchor"]["physical_cell"] == 0
    assert len(prompts) == 2
    assert "27.5 (2.4)" in prompts[0] and "27.0 (2.4)" in prompts[1]


@pytest.mark.parametrize("change", ["source_quote", "source_id", "target_quote", "target_id", "coverage", "duplicate", "no_evidence", "status"])
def test_invalid_or_incomplete_evidence_cannot_become_a_success(ai_case, change):
    snapshot, source, group, mapping, spans, result = ai_case
    if change == "source_quote":
        result["findings"][0]["source_evidence"][0]["quote"] = "999.99"
    elif change == "source_id":
        result["findings"][0]["source_evidence"][0]["span_id"] = "invented"
    elif change == "target_quote":
        result["findings"][0]["target_quote"] = "invented"
    elif change == "target_id":
        result["findings"][0]["target_id"] = "other-document"
    elif change == "coverage":
        result["assessments"].pop()
    elif change == "duplicate":
        result["assessments"].append(result["assessments"][0])
    elif change == "no_evidence":
        result["assessments"][0]["source_evidence"] = []
    else:
        result["assessments"][1]["status"] = "assessed"
    with pytest.raises(ValueError):
        validate_comparison(json.dumps(result), group, spans, snapshot.content_hash)


@pytest.mark.parametrize("has_child_finding", [True, False])
def test_parent_table_finding_requires_a_grounded_child_finding(ai_case, has_child_finding):
    snapshot, source, group, mapping, spans, result = ai_case
    result["assessments"][0]["status"] = "finding"
    if not has_child_finding:
        result["findings"] = []
        result["assessments"][1]["status"] = "assessed"
        with pytest.raises(ValueError, match="Finding and assessment states disagree"):
            validate_comparison(json.dumps(result), group, spans, snapshot.content_hash)
    else:
        checked = validate_comparison(json.dumps(result), group, spans, snapshot.content_hash)
        assert len(checked["findings"]) == 1
        assert checked["findings"][0]["target_id"] == group["units"][1].unit_id


@pytest.mark.parametrize("content", ["", "```json\n{}\n```", '{"schema_version":1,"schema_version":1}', '{"schema_version":NaN}'])
def test_structured_output_requires_one_valid_json_object(content):
    with pytest.raises(ValueError):
        parse_response(content, AIComparison)


def test_missing_sources_do_not_call_ai_or_become_clean(ai_case):
    snapshot, source, group, mapping, spans, result = ai_case

    async def send(_prompt):
        pytest.fail("No usable source evidence")

    response = asyncio.run(AIReviewService(snapshot.model_dump(), []).review_group(group, send))
    assert response["status"] == "unverified" and response["findings"] == []


def test_unknown_source_page_is_rejected(ai_case):
    snapshot, source, group, mapping, spans, result = ai_case
    mapping.selections[0].page_indices = [999]
    with pytest.raises(ValueError, match="page"):
        validate_mapping(mapping.model_dump_json(), [source], {source.asset_id})


def test_mapping_preserves_ambiguity_without_a_comparison_call(ai_case):
    snapshot, source, group, mapping, spans, result = ai_case
    mapping.status = "ambiguous"
    calls = []

    async def send(prompt):
        calls.append(prompt)
        return StructuredResponse("model", mapping.model_dump_json())

    response = asyncio.run(AIReviewService(snapshot.model_dump(), [source.model_dump()]).review_group(group, send))
    assert response["status"] == "unverified" and response["reason"] == "ambiguous"
    assert len(calls) == 1


def test_table_comparison_includes_captured_notes_even_in_selected_scope(ai_case):
    from QualityReviewAgent.engine.pipeline.schemas import ReviewUnit

    snapshot, source, group, mapping, spans, result = ai_case
    note = ReviewUnit(unit_id="footnote-1", kind="footnote", text="Means use the safety population.", order=999)
    snapshot.units.append(note)
    table = group["units"][0]
    selected = review_groups(snapshot, table.unit_id)[0]
    prompt, _spans = comparison_prompt(selected, mapping, [source])
    assert note in selected["context"]
    assert note.text in prompt


@pytest.mark.parametrize("status", ["captured", "unverified"])
def test_single_figure_scope_retains_context_without_other_targets(status):
    from QualityReviewAgent.engine.pipeline.schemas import ReviewUnit
    from test_word_snapshot import figure_capture

    snapshot = prepare_word_snapshot(figure_capture())
    figure = next(unit for unit in snapshot.units if unit.kind == "figure")
    figure.status = status
    context = ReviewUnit(unit_id="paragraph-context", kind="paragraph", text="Same figure population.", order=0)
    note = ReviewUnit(unit_id="footnote-context", kind="footnote", text="Reported units.", order=999)
    snapshot.units.extend([context, note,
                          ReviewUnit(unit_id="figure-other", kind="figure", text="Other figure", order=2),
                          ReviewUnit(unit_id="table-other", kind="table", text="Other table", order=3)])
    groups = review_groups(snapshot, figure.unit_id)
    if status == "unverified":
        assert groups == []
    else:
        assert len(groups) == 1
        assert groups[0]["units"] == [figure]
        assert context in groups[0]["context"] and note in groups[0]["context"]


def test_revision_uncertainty_is_excluded_from_ai_targets_and_context():
    from test_word_snapshot import figure_capture

    evidence = figure_capture()
    revised = '<w:p><w:pPr><w:rPr><w:del/></w:rPr></w:pPr><w:r><w:t>Uncertain</w:t></w:r></w:p>'
    table = f'<w:tbl><w:tr><w:tc>{paragraph("20")}</w:tc></w:tr></w:tbl>'
    evidence.body_ooxml = evidence.body_ooxml.replace("<w:body>", f'<w:body>{revised}{paragraph("Following")}{table}')
    evidence.current_text = "Uncertain\nFollowing\n20\n"
    evidence.paragraphs = capture("", ["Uncertain", "Following", "20", ""]).paragraphs
    evidence.tables = capture("", [], ["20"]).tables
    groups = review_groups(prepare_word_snapshot(evidence))
    targets = [unit for group in groups for unit in group["units"]]
    context = [unit for group in groups for unit in group["context"]]
    assert any(unit.kind == "cell" and unit.text == "20" for unit in targets)
    assert any(unit.kind == "figure" for unit in targets)
    assert all(unit.text not in {"Uncertain", "Following"} for unit in targets + context)


def test_mapping_includes_full_page_text_beyond_the_old_preview_limit(ai_case):
    _snapshot, source, group, _mapping, _spans, _result = ai_case
    source.pages[0].spans[0].text = "Context " * 500 + "Late evidence: x1 = 23"
    prompt, candidates = mapping_prompt(group, [source])
    assert "Late evidence: x1 = 23" in prompt
    assert "preview_only" not in prompt and "catalog_limited" not in prompt
    assert candidates[source.asset_id] == {0}


def test_mapping_batches_do_not_omit_pages_and_reject_unseen_page_ids(ai_case, monkeypatch):
    import QualityReviewAgent.engine.pipeline.ai_review_service as service

    _snapshot, source, group, mapping, _spans, _result = ai_case
    source.pages[0].spans = source.pages[0].spans[:1]
    source.pages[0].spans[0].text = "Evidence " * 250
    source.pages = [source.pages[0].model_copy(deep=True, update={"page_index": index, "page_number": index + 1}) for index in range(3)]
    base, _candidates = mapping_prompt(group, [source], [])
    monkeypatch.setattr(service, "MAX_PROMPT_CHARS", len(base) + 5000)
    batches = mapping_catalogs(group, [source])
    assert len(batches) == 3
    assert [entry["pages"][0]["page_index"] for batch in batches for entry in batch] == [0, 1, 2]
    for batch in batches:
        prompt, _candidates = mapping_prompt(group, [source], batch)
        assert len(prompt) < service.MAX_PROMPT_CHARS
    _prompt, candidates = mapping_prompt(group, [source], batches[0])
    mapping.selections[0].page_indices = [1]
    with pytest.raises(ValueError, match="page"):
        validate_mapping(mapping.model_dump_json(), [source], candidates)


def test_unrelated_reference_batches_do_not_hide_a_later_ai_match(ai_case):
    _snapshot, _source, _group, mapping, _spans, _result = ai_case
    unrelated = SourceMapping(schema_version=1, status="unresolved", selections=[], explanation="Different subject.")
    combined = merge_mappings([unrelated, mapping])
    assert combined.status == "matched" and combined.selections == mapping.selections
    mapping.status = "ambiguous"
    assert merge_mappings([unrelated, mapping]).status == "ambiguous"


def test_narrative_review_includes_table_context_and_all_factual_claims(ai_case):
    _snapshot, source, _group, mapping, _spans, _result = ai_case
    table = f'<w:tbl><w:tr><w:tc>{paragraph("20")}</w:tc></w:tr></w:tbl>'
    snapshot = prepare_word_snapshot(capture(paragraph("x1 is 20.") + table, ["x1 is 20.", "20"], ["20"]))
    group = next(group for group in review_groups(snapshot) if group["key"].startswith("context-"))
    assert any(unit.kind == "table" for unit in group["context"])
    prompt, _spans = comparison_prompt(group, mapping, [source])
    assert "ALL factual narrative claims" in prompt
    assert "outside table-related review" not in prompt


def test_visual_evidence_preserves_images_source_pages_and_labels(source_pdf):
    import base64
    import fitz
    from QualityReviewAgent.engine.pipeline.visual_evidence import compose_visual_evidence, MAX_IMAGE_BYTES

    original = source_pdf.read_bytes()
    with fitz.open(stream=original, filetype="pdf") as document:
        image = document[0].get_pixmap(alpha=False).tobytes("png")
    result = compose_visual_evidence([("WORD figure-0", base64.b64encode(image).decode("ascii"))],
                                     [("REFERENCE asset-1 page 1", original, 0)])
    assert result.labels == ("WORD figure-0", "REFERENCE asset-1 page 1")
    assert result.image.startswith(b"\x89PNG") and len(result.image) < MAX_IMAGE_BYTES
    pixels = fitz.Pixmap(result.image)
    assert pixels.width == 1600 and pixels.height > 1000
    assert min(pixels.samples) < 100 and max(pixels.samples) == 255
    assert source_pdf.read_bytes() == original


def test_visual_evidence_rejects_invalid_images_instead_of_inventing_pixels():
    from QualityReviewAgent.engine.pipeline.visual_evidence import compose_visual_evidence

    with pytest.raises(ValueError):
        compose_visual_evidence([("WORD figure-0", "not base64!")])
    with pytest.raises(ValueError, match="No visual"):
        compose_visual_evidence([])