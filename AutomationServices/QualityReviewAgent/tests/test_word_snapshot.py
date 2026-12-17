import pytest
from pydantic import ValidationError

from QualityReviewAgent.engine.pipeline.schemas import WordCapture
from QualityReviewAgent.engine.pipeline.word_snapshot import WORD_NS, prepare_word_snapshot


def paragraph(text):
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def capture(body, texts, tables=(), notes=()):
    return WordCapture(
        body_ooxml=f'<w:document xmlns:w="{WORD_NS}"><w:body>{body}</w:body></w:document>',
        current_text="\n".join(texts),
        paragraphs=[{"index": index, "current_text": text} for index, text in enumerate(texts)],
        tables=[{"index": index, "current_text": text} for index, text in enumerate(tables)],
        notes=list(notes),
    )


def test_current_projection_excludes_deleted_and_move_from_text():
    body = """<w:p><w:r><w:t>Current </w:t></w:r>
    <w:del><w:r><w:delText>old</w:delText></w:r></w:del>
    <w:ins><w:r><w:t>new</w:t></w:r></w:ins>
    <w:moveFrom><w:r><w:t>removed move</w:t></w:r></w:moveFrom>
    <w:moveTo><w:r><w:t> moved</w:t></w:r></w:moveTo></w:p>"""
    evidence = capture(body, ["Current new moved"])
    original = evidence.body_ooxml
    snapshot = prepare_word_snapshot(evidence)
    assert snapshot.units[0].text == "Current new moved"
    assert snapshot.units[0].anchor.navigable
    assert snapshot.issues == []
    assert evidence.body_ooxml == original


def test_table_cells_keep_coordinates_spans_and_surrounding_context():
    table = (f'<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>{paragraph("Drug A")}</w:tc></w:tr>'
             f'<w:tr><w:tc>{paragraph("Mean")}</w:tc><w:tc>{paragraph("27.0")}</w:tc></w:tr></w:tbl>')
    snapshot = prepare_word_snapshot(capture(
        paragraph("Demographics") + table + paragraph("Source: Table 1"),
        ["Demographics", "Drug A", "Mean", "27.0", "Source: Table 1"], ["Drug A\nMean\n27.0"],
    ))
    cells = [unit for unit in snapshot.units if unit.kind == "cell"]
    assert len(cells) == 3
    assert cells[0].structure["col_span"] == 2
    assert cells[-1].anchor.row == 1
    assert cells[-1].anchor.physical_cell == 1
    assert cells[-1].anchor.expected_text == "27.0"
    assert all(unit.status == "captured" for unit in snapshot.units)
    assert len([unit for unit in snapshot.units if unit.kind == "paragraph"]) == 2


def test_vertical_merge_is_one_assessment_cell():
    table = (f'<w:tbl><w:tr><w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr>{paragraph("Group")}</w:tc></w:tr>'
             f'<w:tr><w:tc><w:tcPr><w:vMerge/></w:tcPr>{paragraph("")}</w:tc></w:tr></w:tbl>')
    snapshot = prepare_word_snapshot(capture(table, ["Group", ""], ["Group\n"]))
    cells = [unit for unit in snapshot.units if unit.kind == "cell"]
    assert len(cells) == 1
    assert cells[0].structure["row_span"] == 2


def test_deleted_rows_do_not_enter_proposed_final_evidence():
    table = (f'<w:tbl><w:tr><w:trPr><w:del/></w:trPr><w:tc>{paragraph("old")}</w:tc></w:tr>'
             f'<w:tr><w:tc>{paragraph("new")}</w:tc></w:tr></w:tbl>')
    snapshot = prepare_word_snapshot(capture(table, ["new"], ["new"]))
    assert [unit.text for unit in snapshot.units if unit.kind == "cell"] == ["new"]


def test_current_text_disagreement_is_unverified_and_not_navigable():
    snapshot = prepare_word_snapshot(capture(paragraph("old"), ["new"]))
    assert "current_text_projection_mismatch" in snapshot.issues
    assert snapshot.units[0].status == "unverified"
    assert not snapshot.units[0].anchor.navigable


def test_office_projection_preserves_nonbreaking_hyphen_evidence_and_checks_host_text():
    body = '<w:p><w:r><w:t>Drug</w:t><w:noBreakHyphen/><w:t>A</w:t></w:r></w:p>'
    snapshot = prepare_word_snapshot(capture(body, ["DrugA"]))
    assert snapshot.issues == []
    assert snapshot.units[0].text == "Drug\u2011A"
    assert snapshot.units[0].anchor.expected_text == "DrugA"
    assert snapshot.units[0].anchor.navigable
    changed = prepare_word_snapshot(capture(body, ["DrugB"]))
    assert "current_text_projection_mismatch" in changed.issues
    literal = prepare_word_snapshot(capture(paragraph("Drug\u2011A"), ["DrugA"]))
    assert "current_text_projection_mismatch" in literal.issues


def test_word_comment_control_markers_do_not_change_annotation_identity():
    original = capture(paragraph("20"), ["20"])
    marked = capture('<w:p><w:r><w:t>20</w:t></w:r><w:r><w:commentReference w:id="1"/></w:r></w:p>', ["20\x05"])
    snapshot = prepare_word_snapshot(marked)
    assert snapshot.issues == []
    assert snapshot.units[0].text == "20"
    assert snapshot.units[0].anchor.navigable
    assert snapshot.annotation_hash == prepare_word_snapshot(original).annotation_hash


def test_math_omitted_by_word_does_not_invalidate_unrelated_evidence():
    equation = ('<w:p><w:r><w:t>Ratio: </w:t></w:r>'
                '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                '<m:f><m:num><m:r><m:t>20</m:t></m:r></m:num>'
                '<m:den><m:r><m:t>10</m:t></m:r></m:den></m:f></m:oMath></w:p>')
    evidence = capture(paragraph("Stable text") + equation + paragraph("Following"),
                       ["Stable text", "Ratio: ", "Following"])
    raw = evidence.body_ooxml
    snapshot = prepare_word_snapshot(evidence)
    assert snapshot.issues == []
    paragraphs = [unit for unit in snapshot.units if unit.kind == "paragraph"]
    assert paragraphs[0].status == paragraphs[-1].status == "captured"
    assert paragraphs[0].anchor.navigable and paragraphs[-1].anchor.navigable
    assert paragraphs[1].text == "Ratio: 2010"
    assert paragraphs[1].status == "unverified" and not paragraphs[1].anchor.navigable
    assert any(unit.kind == "unsupported" and unit.reason == "math_content_not_supported"
               for unit in snapshot.units)
    assert evidence.body_ooxml == raw
    changed = evidence.model_copy(update={"current_text": "Changed text\nRatio: \nFollowing"})
    assert "current_text_projection_mismatch" in prepare_word_snapshot(changed).issues


@pytest.mark.parametrize("kind", ["footnote", "endnote"])
def test_equations_in_notes_remain_unverified(kind):
    note = capture('<w:p><m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                   '<m:r><m:t>20</m:t></m:r></m:oMath></w:p>', [""])
    evidence = capture(paragraph("Context"), ["Context"], notes=[{
        "kind": kind, "index": 0, "current_text": "", "ooxml": note.body_ooxml,
    }])
    snapshot = prepare_word_snapshot(evidence)
    assert snapshot.units[0].status == "captured"
    assert snapshot.units[-1].text == "20"
    assert snapshot.units[-1].reason == "math_content_not_supported"
    assert snapshot.units[-1].status == "unverified" and not snapshot.units[-1].anchor.navigable


def test_nested_tables_preserve_top_level_word_indices_and_all_evidence():
    nested = f'<w:tbl><w:tr><w:tc>{paragraph("Nested")}</w:tc></w:tr></w:tbl>'
    outer = f'<w:tbl><w:tr><w:tc>{paragraph("Outer")}{nested}</w:tc></w:tr></w:tbl>'
    following = f'<w:tbl><w:tr><w:tc>{paragraph("Following")}</w:tc></w:tr></w:tbl>'
    snapshot = prepare_word_snapshot(capture(outer + following, ["Outer", "Nested", "Following"], ["Outer\nNested", "Following"]))
    assert snapshot.issues == []
    tables = [unit for unit in snapshot.units if unit.kind == "table"]
    assert len(tables) == 3
    assert tables[0].anchor.table_index == 0 and tables[0].anchor.navigable
    assert tables[-1].anchor.table_index == 1 and tables[-1].anchor.navigable
    assert any(unit.kind == "cell" and unit.text == "Nested" for unit in snapshot.units)


def test_complex_paragraph_mark_revision_is_not_silently_flattened():
    body = '<w:p><w:pPr><w:rPr><w:del/></w:rPr></w:pPr><w:r><w:t>text</w:t></w:r></w:p>'
    snapshot = prepare_word_snapshot(capture(body, ["text"]))
    assert "paragraph_mark_revision" in snapshot.issues
    assert snapshot.units[0].status == "unverified"


def test_paragraph_mark_revision_isolated_from_independent_evidence():
    revised = '<w:p><w:pPr><w:rPr><w:del/></w:rPr></w:pPr><w:r><w:t>Part one</w:t></w:r></w:p>'
    table = f'<w:tbl><w:tr><w:tc>{paragraph("20")}</w:tc></w:tr></w:tbl>'
    evidence = capture(paragraph("Before") + revised + paragraph("Part two") + table,
                       ["Before", "Part one", "Part two", "20"], ["20"])
    original = evidence.body_ooxml
    snapshot = prepare_word_snapshot(evidence)
    assert snapshot.issues == ["paragraph_mark_revision"]
    affected = [unit for unit in snapshot.units if unit.text in {"Part one", "Part two"}]
    assert len(affected) == 2
    assert all(unit.status == "unverified" and not unit.anchor.navigable for unit in affected)
    independent = [unit for unit in snapshot.units if unit.text in {"Before", "20"}]
    assert len(independent) == 3
    assert all(unit.status == "captured" and unit.anchor.navigable for unit in independent)
    assert evidence.body_ooxml == original
    mismatch = evidence.model_copy(update={"current_text": "Different medical value"})
    assert all(unit.status == "unverified" for unit in prepare_word_snapshot(mismatch).units)


def test_paragraph_mark_revision_blocks_its_entire_table_but_not_next_table():
    revised = '<w:p><w:pPr><w:rPr><w:del/></w:rPr></w:pPr><w:r><w:t>Group</w:t></w:r></w:p>'
    affected = f'<w:tbl><w:tr><w:tc>{revised}</w:tc><w:tc>{paragraph("20")}</w:tc></w:tr></w:tbl>'
    independent = f'<w:tbl><w:tr><w:tc>{paragraph("23")}</w:tc></w:tr></w:tbl>'
    snapshot = prepare_word_snapshot(capture(affected + independent, ["Group", "20", "23"], ["Group\n20", "23"]))
    uncertain = [unit for unit in snapshot.units if unit.unit_id == "table-0" or unit.parent_id == "table-0"]
    assert len(uncertain) == 3
    assert all(unit.status == "unverified" and not unit.anchor.navigable for unit in uncertain)
    supported = [unit for unit in snapshot.units if unit.unit_id == "table-1" or unit.parent_id == "table-1"]
    assert len(supported) == 2
    assert all(unit.status == "captured" and unit.anchor.navigable for unit in supported)


def test_notes_have_separate_evidence_and_current_text_checks():
    note = capture(paragraph("Safety population"), ["Safety population"])
    evidence = capture(paragraph("Table context"), ["Table context"], notes=[{
        "kind": "footnote", "index": 0, "current_text": "Safety population", "ooxml": note.body_ooxml,
    }])
    snapshot = prepare_word_snapshot(evidence)
    assert snapshot.units[-1].kind == "footnote"
    assert snapshot.units[-1].anchor.note_index == 0
    assert snapshot.units[-1].status == "captured"


def test_snapshot_identity_changes_with_context_not_capture_time():
    first = capture(paragraph("Population A"), ["Population A"])
    second = first.model_copy(update={"captured_at": None})
    assert prepare_word_snapshot(first).content_hash == prepare_word_snapshot(second).content_hash
    different = capture(paragraph("Population B"), ["Population B"])
    assert prepare_word_snapshot(first).content_hash != prepare_word_snapshot(different).content_hash


def test_xml_entities_are_rejected_without_resolving_external_content():
    evidence = capture(paragraph("text"), ["text"])
    evidence.body_ooxml = '<!DOCTYPE document [<!ENTITY external SYSTEM "file:///not-allowed">]>' + evidence.body_ooxml
    with pytest.raises(ValueError, match="DTD"):
        prepare_word_snapshot(evidence)


def test_capture_contract_rejects_other_revision_policy_and_unknown_fields():
    evidence = capture(paragraph("text"), ["text"]).model_dump()
    with pytest.raises(ValidationError):
        WordCapture.model_validate({**evidence, "revision_policy": "original"})
    with pytest.raises(ValidationError):
        WordCapture.model_validate({**evidence, "source_dir": "untrusted"})


def test_annotation_hash_tolerates_comments_and_equivalent_run_splits():
    original = capture(paragraph("x1 = 20"), ["x1 = 20"])
    marked = capture('<w:p w:rsidR="123"><w:r><w:t xml:space="preserve">x1 = </w:t></w:r>'
                     '<w:commentRangeStart w:id="1"/><w:r><w:rPr/><w:t>20</w:t></w:r>'
                     '<w:commentRangeEnd w:id="1"/><w:r><w:rPr><w:rStyle w:val="CommentReference"/>'
                     '</w:rPr><w:commentReference w:id="1"/></w:r></w:p>', ["x1 = 20"])
    assert prepare_word_snapshot(original).annotation_hash == prepare_word_snapshot(marked).annotation_hash


@pytest.mark.parametrize("replacement", [
    '<w:r><w:rPr><w:b/></w:rPr><w:t>x1 = 20</w:t></w:r>',
    '<w:ins w:id="1"><w:r><w:t>x1 = 20</w:t></w:r></w:ins>',
    '<w:del w:id="1"><w:r><w:delText>23</w:delText></w:r></w:del><w:r><w:t>x1 = 20</w:t></w:r>',
    '<w:r><w:t>x1 = 23</w:t></w:r>',
])
def test_annotation_hash_still_detects_text_formatting_and_revisions(replacement):
    original = capture(paragraph("x1 = 20"), ["x1 = 20"])
    changed = capture(f"<w:p>{replacement}</w:p>", ["x1 = 20"])
    assert prepare_word_snapshot(original).annotation_hash != prepare_word_snapshot(changed).annotation_hash


def test_annotation_hash_detects_table_geometry_changes():
    table = f'<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="1"/></w:tcPr>{paragraph("20")}</w:tc></w:tr></w:tbl>'
    first = capture(table, ["20"], ["20"])
    second = capture(table.replace('w:val="1"', 'w:val="2"'), ["20"], ["20"])
    assert prepare_word_snapshot(first).annotation_hash != prepare_word_snapshot(second).annotation_hash


def figure_capture(image_base64="aW1hZ2U="):
    from QualityReviewAgent.engine.pipeline.schemas import WordPictureCapture

    drawing = ('<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
               '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"/>'
               '</wp:inline></w:drawing></w:r></w:p>')
    evidence = capture(drawing, [""])
    evidence.pictures = [WordPictureCapture(index=0, current_text="", image_base64=image_base64,
                                           alt_title="Figure 1: x1", width=600, height=300)]
    return evidence


def packaged_figure_capture():
    evidence = figure_capture()
    document = evidence.body_ooxml.replace(
        '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"/>',
        '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:blipFill><a:blip r:embed="image-1"/></pic:blipFill></pic:pic>',
    )
    evidence.body_ooxml = (
        '<pkg:package xmlns:pkg="http://schemas.microsoft.com/office/2006/xmlPackage" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<pkg:part pkg:name="/word/document.xml"><pkg:xmlData>{document}</pkg:xmlData></pkg:part>'
        '<pkg:part pkg:name="/word/_rels/document.xml.rels"><pkg:xmlData>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="image-1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
        'Target="media/image1.png"/></Relationships></pkg:xmlData></pkg:part>'
        '<pkg:part pkg:name="/word/media/image1.png" pkg:contentType="image/png">'
        '<pkg:binaryData>aW1hZ2U=</pkg:binaryData></pkg:part></pkg:package>'
    )
    return evidence


def test_annotation_identity_uses_unchanged_embedded_image_not_regenerated_export():
    original = packaged_figure_capture()
    regenerated = original.model_copy(deep=True)
    regenerated.pictures[0].image_base64 = "cmVyZW5kZXJlZA=="
    first, second = prepare_word_snapshot(original), prepare_word_snapshot(regenerated)
    assert first.annotation_hash == second.annotation_hash
    assert first.content_hash != second.content_hash
    assert original.pictures[0].image_base64 == "aW1hZ2U="
    assert regenerated.pictures[0].image_base64 == "cmVyZW5kZXJlZA=="


def test_annotation_identity_detects_changed_embedded_image_with_same_export():
    original = packaged_figure_capture()
    changed = original.model_copy(update={"body_ooxml": original.body_ooxml.replace(
        "<pkg:binaryData>aW1hZ2U=", "<pkg:binaryData>Y2hhbmdlZA==",
    )})
    assert prepare_word_snapshot(original).annotation_hash != prepare_word_snapshot(changed).annotation_hash


@pytest.mark.parametrize("replacement", [
    'TargetMode="External" Target="https://example.invalid/image.png"',
    'Target="media/missing.png"',
])
def test_annotation_identity_keeps_export_checks_without_owned_image(replacement):
    original = packaged_figure_capture()
    original.body_ooxml = original.body_ooxml.replace('Target="media/image1.png"', replacement)
    changed = original.model_copy(deep=True)
    changed.pictures[0].image_base64 = "Y2hhbmdlZA=="
    assert prepare_word_snapshot(original).annotation_hash != prepare_word_snapshot(changed).annotation_hash


@pytest.mark.parametrize("change", ["malformed_image", "duplicate_part", "duplicate_relationship"])
def test_annotation_identity_rejects_invalid_embedded_image_bindings(change):
    original = packaged_figure_capture()
    if change == "malformed_image":
        original.body_ooxml = original.body_ooxml.replace("<pkg:binaryData>aW1hZ2U=", "<pkg:binaryData>???")
    elif change == "duplicate_part":
        original.body_ooxml = original.body_ooxml.replace("</pkg:package>", '<pkg:part pkg:name="/word/media/image1.png"/></pkg:package>')
    else:
        original.body_ooxml = original.body_ooxml.replace("</Relationships>", '<Relationship Id="image-1"/></Relationships>')
    with pytest.raises(ValueError):
        prepare_word_snapshot(original)


def test_annotation_identity_preserves_image_crop_and_display_dimensions():
    original = packaged_figure_capture()
    cropped = original.model_copy(update={"body_ooxml": original.body_ooxml.replace(
        "</pic:blipFill>", '<a:srcRect l="1000"/></pic:blipFill>',
    )})
    resized = original.model_copy(deep=True)
    resized.pictures[0].width += 1
    identity = prepare_word_snapshot(original).annotation_hash
    assert prepare_word_snapshot(cropped).annotation_hash != identity
    assert prepare_word_snapshot(resized).annotation_hash != identity


@pytest.mark.parametrize("text", ["", "Visible table text"])
def test_image_only_table_containers_are_not_empty_text_targets(text):
    from QualityReviewAgent.engine.pipeline.ai_review_service import review_groups

    evidence = figure_capture()
    evidence.body_ooxml = evidence.body_ooxml.replace(
        "<w:body>", "<w:body><w:tbl><w:tr><w:tc>",
    ).replace("</w:body>", "</w:tc></w:tr></w:tbl></w:body>")
    if text:
        evidence.body_ooxml = evidence.body_ooxml.replace("<w:p>", f"<w:p><w:r><w:t>{text}</w:t></w:r>")
    projection = capture("", [text], [text])
    evidence.current_text = projection.current_text
    evidence.paragraphs = projection.paragraphs
    evidence.tables = projection.tables
    snapshot = prepare_word_snapshot(evidence)
    containers = [unit for unit in snapshot.units if unit.kind in {"table", "cell"}]
    assert len(containers) == 2
    assert all(unit.status == ("captured" if text else "unverified") for unit in containers)
    if not text:
        assert all(unit.reason == "non_text_content" and not unit.anchor.navigable for unit in containers)
    targets = [unit for group in review_groups(snapshot) for unit in group["units"]]
    assert any(unit.kind == "figure" and unit.status == "captured" for unit in targets)
    assert all(unit.text.strip() or unit.kind == "figure" for unit in targets)


def test_inline_figures_have_owned_image_identity_and_word_anchor():
    evidence = figure_capture()
    snapshot = prepare_word_snapshot(evidence)
    figure = next(unit for unit in snapshot.units if unit.kind == "figure")
    assert figure.text == "Figure 1: x1"
    assert figure.anchor.picture_index == 0 and figure.anchor.navigable
    assert not any(unit.kind == "unsupported" for unit in snapshot.units)
    changed = prepare_word_snapshot(figure_capture("Y2hhbmdlZA=="))
    assert snapshot.annotation_hash != changed.annotation_hash
    assert snapshot.content_hash != changed.content_hash


def test_annotation_hash_tolerates_regenerated_paragraph_and_drawing_identifiers():
    original = figure_capture()
    original.body_ooxml = original.body_ooxml.replace(
        "<w:p>", '<w:p xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
        'w14:paraId="12345678" w14:textId="12345678" w:rsidR="12345678" w:rsidRDefault="12345678">',
    ).replace(
        "<wp:inline ", '<wp:inline xmlns:wp14="http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing" '
        'wp14:anchorId="12345678" wp14:editId="12345678" ',
    )
    regenerated = original.model_copy(update={"body_ooxml": original.body_ooxml.replace("12345678", "87654321")})
    assert prepare_word_snapshot(original).annotation_hash == prepare_word_snapshot(regenerated).annotation_hash
    changed = regenerated.model_copy(deep=True)
    changed.pictures[0].image_base64 = "Y2hhbmdlZA=="
    assert prepare_word_snapshot(original).annotation_hash != prepare_word_snapshot(changed).annotation_hash


@pytest.mark.parametrize("attribute", ["paraId", "textId"])
def test_annotation_hash_preserves_identically_named_foreign_attributes(attribute):
    original = capture(f'<w:p xmlns:other="urn:synthetic" other:{attribute}="12345678"><w:r><w:t>text</w:t></w:r></w:p>', ["text"])
    changed = original.model_copy(update={"body_ooxml": original.body_ooxml.replace("12345678", "87654321")})
    assert prepare_word_snapshot(original).annotation_hash != prepare_word_snapshot(changed).annotation_hash


def test_annotation_hash_tolerates_generated_glossary_references_without_changing_raw_capture():
    identity = "12345678123456781234567812345678"
    original = capture(paragraph("Current evidence"), ["Current evidence"])
    original.body_ooxml = (
        f'<pkg:package xmlns:pkg="http://schemas.microsoft.com/office/2006/xmlPackage" xmlns:w="{WORD_NS}">'
        f'<pkg:part pkg:name="/word/document.xml"><pkg:xmlData><w:document><w:body>{paragraph("Current evidence")}'
        f'<w:sdt><w:sdtPr><w:placeholder><w:docPart w:val="{identity}"/></w:placeholder></w:sdtPr></w:sdt>'
        '</w:body></w:document></pkg:xmlData></pkg:part>'
        '<pkg:part pkg:name="/word/glossary/document.xml"><pkg:xmlData><w:glossaryDocument><w:docParts><w:docPart>'
        f'<w:docPartPr><w:name w:val="{identity}"/><w:guid w:val="{{{identity}}}"/></w:docPartPr>'
        '</w:docPart></w:docParts></w:glossaryDocument></pkg:xmlData></pkg:part></pkg:package>'
    )
    raw = original.body_ooxml
    regenerated = original.model_copy(update={"body_ooxml": raw.replace(identity, "87654321876543218765432187654321")})
    assert prepare_word_snapshot(original).annotation_hash == prepare_word_snapshot(regenerated).annotation_hash
    assert original.body_ooxml == raw
    changed = regenerated.model_copy(update={"body_ooxml": regenerated.body_ooxml.replace("Current evidence", "Changed evidence")})
    assert prepare_word_snapshot(original).annotation_hash != prepare_word_snapshot(changed).annotation_hash


def test_missing_figure_image_is_not_marked_as_captured():
    snapshot = prepare_word_snapshot(figure_capture(""))
    assert any(unit.kind == "unsupported" and unit.status == "unverified" for unit in snapshot.units)
    assert not any(unit.kind == "figure" for unit in snapshot.units)