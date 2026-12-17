"""Read-only, source-preserving projection of an Office current-text capture."""

import base64
import hashlib
import json
import posixpath
import re

from lxml import etree

from .schemas import ReviewSnapshot, ReviewUnit, WordAnchor, WordCapture


WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
NAMESPACES = {"w": WORD_NS}
REMOVED_TAGS = {
    "del", "delText", "delInstrText", "moveFrom", "pPrChange", "rPrChange",
    "tblPrChange", "tblGridChange", "trPrChange", "tcPrChange", "sectPrChange",
}
WRAPPER_TAGS = {"ins", "moveTo", "sdt", "sdtContent", "customXml"}
SERIALIZATION_ATTRIBUTES = {
    "{http://schemas.microsoft.com/office/word/2010/wordml}paraId",
    "{http://schemas.microsoft.com/office/word/2010/wordml}textId",
    "{http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing}anchorId",
    "{http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing}editId",
}


def reviewed_text_key(text: str) -> str:
    return " ".join(text.replace("\x05", "").replace("\x07", " ").split())


def _tag(element) -> str:
    return etree.QName(element).localname if isinstance(element.tag, str) else ""


def _children(element, name: str):
    for child in element:
        if child.tag == f"{{{WORD_NS}}}{name}":
            yield child
        elif _tag(child) in WRAPPER_TAGS:
            yield from _children(child, name)


def _number(element, path: str, default: int = 1) -> int:
    match = element.find(path, NAMESPACES)
    value = int(match.get(f"{{{WORD_NS}}}val", str(default))) if match is not None else default
    if not 0 <= value <= 10000:
        raise ValueError("Invalid table geometry in Word evidence.")
    return value


def _parse_body(xml: str):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    try:
        root = etree.fromstring(xml.encode("utf-8"), parser=parser)
    except (etree.XMLSyntaxError, ValueError) as error:
        raise ValueError("Word evidence is not supported XML.") from error
    if root.getroottree().docinfo.doctype or any(isinstance(element, etree._Entity) for element in root.iter()):
        raise ValueError("DTD and entity declarations are not allowed in Word evidence.")
    if sum(1 for _element in root.iter()) > 200000:
        raise ValueError("Word evidence exceeds the XML element limit.")
    _normalize_glossary_references(root)
    bodies = [root] if root.tag == f"{{{WORD_NS}}}body" else root.findall(".//w:body", NAMESPACES)
    if len(bodies) != 1:
        raise ValueError("Word evidence must contain one document body.")
    return bodies[0]


def _normalize_glossary_references(root):
    prefix = "qr-generated-"
    while any(value.startswith(prefix) for element in root.iter() for value in element.attrib.values()):
        prefix = "_" + prefix
    identities = {}
    for properties in root.iter(f"{{{WORD_NS}}}docPartPr"):
        name = properties.find("w:name", NAMESPACES)
        value = name.get(f"{{{WORD_NS}}}val", "") if name is not None else ""
        if not re.fullmatch(r"[0-9a-fA-F]{32}", value):
            continue
        token = f"{prefix}glossary-{len(identities)}"
        identities[value] = token
        guid = properties.find("w:guid", NAMESPACES)
        if guid is not None and guid.get(f"{{{WORD_NS}}}val"):
            identities[guid.get(f"{{{WORD_NS}}}val")] = token + "-guid"
    for element in root.iter():
        attribute = "styleId" if element.tag == f"{{{WORD_NS}}}style" else "val"
        if element.tag not in {f"{{{WORD_NS}}}{name}" for name in (
            "style", "docPart", "name", "guid", "pStyle", "rStyle", "tblStyle", "basedOn", "next", "link",
        )}:
            continue
        key = f"{{{WORD_NS}}}{attribute}"
        if element.get(key) in identities:
            element.set(key, identities[element.get(key)])


def _project(body):
    issues = []
    for element in list(body.iter()):
        name = _tag(element)
        if name == "pPr" and element.find("w:rPr/w:del", NAMESPACES) is not None:
            issues.append("paragraph_mark_revision")
        if name == "cellMerge":
            issues.append("cell_merge_revision")
        deleted_row = name == "tr" and element.find("w:trPr/w:del", NAMESPACES) is not None
        deleted_cell = name == "tc" and element.find("w:tcPr/w:cellDel", NAMESPACES) is not None
        if name in REMOVED_TAGS or deleted_row or deleted_cell:
            parent = element.getparent()
            if parent is not None:
                parent.remove(element)
    return issues


def _paragraph_text(paragraph, *, office: bool = False) -> str:
    pieces = []
    for element in paragraph.iter():
        name = _tag(element)
        if office and element.tag != f"{{{WORD_NS}}}{name}":
            continue
        if name == "t":
            pieces.append(element.text or "")
        elif name == "tab":
            pieces.append("\t")
        elif name in {"br", "cr"}:
            pieces.append("\n")
        elif name == "noBreakHyphen" and not office:
            pieces.append("\u2011")
    return "".join(pieces)


def _text(element, *, office: bool = False) -> str:
    if _tag(element) == "p":
        return _paragraph_text(element, office=office)
    return "\n".join(_paragraph_text(paragraph, office=office) for paragraph in element.iter(f"{{{WORD_NS}}}p"))


def _range_map(elements, captures):
    if len(elements) != len(captures) or [item.index for item in captures] != list(range(len(captures))):
        return {}
    return {
        element: index for index, (element, capture) in enumerate(zip(elements, captures))
        if reviewed_text_key(_text(element, office=True)) == reviewed_text_key(capture.current_text)
    }


def _append_annotation_node(nodes, node):
    if node is None:
        return
    if nodes and node[0] == nodes[-1][0] == "word-run" and node[1:3] == nodes[-1][1:3]:
        payload = list(nodes[-1][3])
        for child in node[3]:
            _append_annotation_node(payload, child)
        nodes[-1] = (*node[:3], tuple(payload))
    elif nodes and node[0] == nodes[-1][0] == f"{{{WORD_NS}}}t" and node[1] == nodes[-1][1]:
        nodes[-1] = (node[0], node[1], nodes[-1][2] + node[2], ())
    else:
        nodes.append(node)


def _annotation_node(element):
    if not isinstance(element.tag, str):
        return None
    if element.tag in {f"{{{WORD_NS}}}{name}" for name in (
        "commentRangeStart", "commentRangeEnd", "commentReference", "proofErr",
    )}:
        return None
    attributes = tuple(sorted((name, value) for name, value in element.attrib.items()
                              if not name.startswith(f"{{{WORD_NS}}}rsid")
                              and name not in SERIALIZATION_ATTRIBUTES
                              and not (element.tag == f"{{{WORD_NS}}}t" and name == "{http://www.w3.org/XML/1998/namespace}space")))
    children = []
    for child in element:
        _append_annotation_node(children, _annotation_node(child))
    if element.tag == f"{{{WORD_NS}}}r":
        properties = next((child for child in children if child[0] == f"{{{WORD_NS}}}rPr"), None)
        payload = tuple(child for child in children if child[0] != f"{{{WORD_NS}}}rPr")
        if not payload:
            return None
        if properties and not properties[1] and not properties[2] and not properties[3]:
            properties = None
        return ("word-run", attributes, properties, payload)
    text = element.text or ""
    if len(element) and not text.strip():
        text = ""
    return (element.tag, attributes, text, tuple(children))


def _annotation_captures(items):
    return [{**item.model_dump(), "current_text": item.current_text.replace("\x05", "")} for item in items]


def _annotation_pictures(body, pictures):
    values = _annotation_captures(pictures)
    package_ns = "http://schemas.microsoft.com/office/2006/xmlPackage"
    relationship_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    reference_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    drawing_ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
    inline_ns = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
    picture_ns = "http://schemas.openxmlformats.org/drawingml/2006/picture"
    root = body.getroottree().getroot()
    if root.tag != f"{{{package_ns}}}package" or not pictures:
        return values
    part_list = root.findall(f"{{{package_ns}}}part")
    parts = {part.get(f"{{{package_ns}}}name"): part for part in part_list}
    if len(parts) != len(part_list):
        raise ValueError("Duplicate Word package part identity.")
    document_part = next((part for part in body.iterancestors() if part.tag == f"{{{package_ns}}}part"), None)
    if document_part is None:
        return values
    document_name = document_part.get(f"{{{package_ns}}}name", "")
    relationship_name = posixpath.join(posixpath.dirname(document_name), "_rels", posixpath.basename(document_name) + ".rels")
    relationship_part = parts.get(relationship_name)
    if relationship_part is None:
        return values
    relationships = list(relationship_part.iter(f"{{{relationship_ns}}}Relationship"))
    by_id = {relationship.get("Id"): relationship for relationship in relationships}
    if len(by_id) != len(relationships):
        raise ValueError("Duplicate Word image relationship identity.")
    drawings = [element for element in body.iter(f"{{{WORD_NS}}}drawing")
                if element.find(f".//{{{inline_ns}}}inline") is not None
                and element.find(f".//{{{picture_ns}}}pic") is not None]
    if len(drawings) != len(pictures) or [picture.index for picture in pictures] != list(range(len(drawings))):
        return values
    for drawing, value in zip(drawings, values):
        blips = drawing.findall(f".//{{{drawing_ns}}}blip")
        if len(blips) != 1 or blips[0].get(f"{{{reference_ns}}}link"):
            continue
        relationship = by_id.get(blips[0].get(f"{{{reference_ns}}}embed"))
        if relationship is None:
            continue
        value["embedded_reference"] = sorted(relationship.attrib.items())
        if relationship.get("Type") != f"{reference_ns}/image" or relationship.get("TargetMode", "Internal") != "Internal":
            continue
        target = posixpath.normpath(posixpath.join(posixpath.dirname(document_name), relationship.get("Target", "")))
        part = parts.get(target)
        binary = part.find(f"{{{package_ns}}}binaryData") if part is not None else None
        if binary is None or not (part.get(f"{{{package_ns}}}contentType", "").startswith("image/")):
            continue
        content = base64.b64decode("".join((binary.text or "").split()), validate=True)
        if not content:
            raise ValueError("Embedded Word image is empty.")
        value.pop("image_base64")
        value["embedded_image_sha256"] = hashlib.sha256(content).hexdigest()
        value["embedded_image_type"] = part.get(f"{{{package_ns}}}contentType")
    return values


def _paragraph_revision_regions(body):
    paragraphs = list(body.iter(f"{{{WORD_NS}}}p"))
    regions = set()
    for index, paragraph in enumerate(paragraphs):
        if paragraph.find("w:pPr/w:rPr/w:del", NAMESPACES) is None:
            continue
        for affected in paragraphs[index:index + 2]:
            tables = [ancestor for ancestor in affected.iterancestors()
                      if ancestor.tag == f"{{{WORD_NS}}}tbl"]
            regions.add(tables[-1] if tables else affected)
    return regions


def prepare_word_snapshot(capture: WordCapture) -> ReviewSnapshot:
    body = _parse_body(capture.body_ooxml)
    annotation_content = [capture.revision_policy, _annotation_node(body), capture.current_text.replace("\x05", ""),
                          _annotation_captures(capture.tables), _annotation_captures(capture.paragraphs),
                          _annotation_pictures(body, capture.pictures)]
    revision_regions = _paragraph_revision_regions(body)
    issues = _project(body)
    paragraphs = list(body.iter(f"{{{WORD_NS}}}p"))
    tables = list(body.iter(f"{{{WORD_NS}}}tbl"))
    top_level_tables = [table for table in tables
                        if not any(ancestor.tag == f"{{{WORD_NS}}}tbl" for ancestor in table.iterancestors())]
    paragraph_map = _range_map(paragraphs, capture.paragraphs)
    table_map = _range_map(top_level_tables, capture.tables)
    parity = reviewed_text_key(_text(body, office=True)) == reviewed_text_key(capture.current_text)
    if not parity:
        issues.append("current_text_projection_mismatch")
    if len(table_map) != len(top_level_tables):
        issues.append("table_range_mapping_incomplete")
    order = {element: index for index, element in enumerate(body.iter())}
    revision_orders = {order[element] for region in revision_regions for element in region.iter() if element in order}
    units = []
    table_ids = {table: f"table-{index}" for index, table in enumerate(tables)}

    for index, paragraph in enumerate(paragraphs):
        if any(ancestor.tag == f"{{{WORD_NS}}}tbl" for ancestor in paragraph.iterancestors()):
            continue
        text = _text(paragraph)
        style = paragraph.find("w:pPr/w:pStyle", NAMESPACES)
        units.append(ReviewUnit(
            unit_id=f"paragraph-{index}", kind="paragraph", text=text, order=order[paragraph],
            structure={"style": style.get(f"{{{WORD_NS}}}val", "") if style is not None else ""},
            anchor=WordAnchor(kind="paragraph", paragraph_index=paragraph_map.get(paragraph),
                              expected_text=_text(paragraph, office=True), navigable=paragraph in paragraph_map and parity),
        ))

    for table in tables:
        table_id = table_ids[table]
        table_index = table_map.get(table)
        rows = list(_children(table, "tr"))
        table_unit = ReviewUnit(
            unit_id=table_id, kind="table", text=_text(table), order=order[table],
            structure={"rows": len(rows)},
            anchor=WordAnchor(kind="table", table_index=table_index, expected_text=_text(table, office=True),
                              navigable=table_index is not None and parity),
        )
        units.append(table_unit)
        active_merges = {}
        for row_index, row in enumerate(rows):
            column = _number(row, "w:trPr/w:gridBefore", 0)
            next_merges = {}
            for physical_index, cell in enumerate(_children(row, "tc")):
                span = _number(cell, "w:tcPr/w:gridSpan")
                if span < 1:
                    raise ValueError("Word cell spans must be positive.")
                text = _text(cell)
                merge = cell.find("w:tcPr/w:vMerge", NAMESPACES)
                continuation = merge is not None and merge.get(f"{{{WORD_NS}}}val", "continue") == "continue"
                previous = active_merges.get(column) if continuation else None
                if previous is not None and previous.structure["col_span"] == span and not text.strip():
                    previous.structure["row_span"] += 1
                    next_merges[column] = previous
                    column += span
                    continue
                unit = ReviewUnit(
                    unit_id=f"{table_id}-r{row_index}-c{physical_index}", kind="cell", text=text,
                    parent_id=table_id, order=order[cell],
                    structure={"row": row_index, "col": column, "physical_cell": physical_index,
                               "col_span": span, "row_span": 1},
                    anchor=WordAnchor(kind="cell", table_index=table_index, row=row_index,
                                      physical_cell=physical_index, expected_text=_text(cell, office=True),
                                      navigable=table_index is not None and parity and not continuation),
                    status="unverified" if continuation else "captured",
                    reason="unsupported_merge_continuation" if continuation else "",
                )
                units.append(unit)
                if merge is not None:
                    next_merges[column] = unit
                column += span
            active_merges = next_merges

    note_keys = set()
    for note in capture.notes:
        key = (note.kind, note.index)
        if key in note_keys:
            raise ValueError("Duplicate Word note identity.")
        note_keys.add(key)
        note_body = _parse_body(note.ooxml)
        annotation_content.append([note.kind, note.index, note.current_text.replace("\x05", ""), _annotation_node(note_body)])
        note_issues = _project(note_body)
        note_text = _text(note_body)
        note_has_math = next(note_body.iter(f"{{{MATH_NS}}}oMath"), None) is not None
        note_valid = not note_issues and not note_has_math and reviewed_text_key(_text(note_body, office=True)) == reviewed_text_key(note.current_text)
        units.append(ReviewUnit(
            unit_id=f"{note.kind}-{note.index}", kind=note.kind, text=note_text,
            order=len(order) + len(units),
            anchor=WordAnchor(kind=note.kind, note_index=note.index, expected_text=_text(note_body, office=True), navigable=note_valid),
            status="captured" if note_valid else "unverified",
            reason="math_content_not_supported" if note_has_math else "" if note_valid else "note_projection_mismatch",
        ))

    inline_ns = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
    picture_ns = "http://schemas.openxmlformats.org/drawingml/2006/picture"
    drawings = [element for element in body.iter(f"{{{WORD_NS}}}drawing")
                if element.find(f".//{{{inline_ns}}}inline") is not None
                and element.find(f".//{{{picture_ns}}}pic") is not None]
    captured_drawings = set()
    if len(drawings) == len(capture.pictures) and [picture.index for picture in capture.pictures] == list(range(len(drawings))):
        for drawing, picture in zip(drawings, capture.pictures):
            if not picture.image_base64:
                continue
            captured_drawings.add(drawing)
            units.append(ReviewUnit(
                unit_id=f"figure-{picture.index}", kind="figure", order=order[drawing],
                text=picture.alt_title or picture.alt_description or f"Figure {picture.index + 1}",
                structure={"picture_index": picture.index, "width": picture.width, "height": picture.height,
                           "image_hash": hashlib.sha256(picture.image_base64.encode("ascii")).hexdigest()},
                anchor=WordAnchor(kind="figure", picture_index=picture.index,
                                  expected_text=picture.current_text, navigable=parity),
            ))
    elif capture.pictures:
        issues.append("figure_range_mapping_incomplete")
    non_text_orders = set()
    for index, element in enumerate(body.iter()):
        if _tag(element) in {"drawing", "pict", "object", "altChunk", "txbxContent"}:
            non_text_orders.update(order[ancestor] for ancestor in element.iterancestors()
                                   if ancestor in order and _tag(ancestor) in {"tbl", "tc"})
            if element not in captured_drawings:
                units.append(ReviewUnit(unit_id=f"unsupported-{index}", kind="unsupported", text="",
                                        order=index, status="unverified", reason="embedded_content_not_supported"))
    math_orders = set()
    for equation in body.iter(f"{{{MATH_NS}}}oMath"):
        math_orders.update(order[ancestor] for ancestor in equation.iterancestors() if ancestor in order)
        units.append(ReviewUnit(
            unit_id=f"math-{order[equation]}", kind="unsupported",
            text="".join(element.text or "" for element in equation.iter(f"{{{MATH_NS}}}t")),
            order=order[equation], status="unverified", reason="math_content_not_supported",
        ))
    for unit in units:
        if unit.order in math_orders:
            unit.status = "unverified"
            unit.reason = "math_content_not_supported"
            if unit.anchor:
                unit.anchor.navigable = False
        if unit.order in revision_orders:
            unit.status = "unverified"
            unit.reason = unit.reason or "paragraph_mark_revision"
            if unit.anchor:
                unit.anchor.navigable = False
        if unit.kind in {"table", "cell"} and unit.order in non_text_orders and not unit.text.strip():
            unit.status = "unverified"
            unit.reason = unit.reason or "non_text_content"
            if unit.anchor:
                unit.anchor.navigable = False
    if not parity or issues:
        reason = ",".join(dict.fromkeys(issues))
        for unit in units:
            if not parity or "cell_merge_revision" in issues:
                unit.status = "unverified"
                unit.reason = unit.reason or reason
                if unit.anchor:
                    unit.anchor.navigable = False
    units.sort(key=lambda unit: unit.order)
    canonical = json.dumps({
        "revision_policy": capture.revision_policy,
        "units": [unit.model_dump() for unit in units], "issues": sorted(set(issues)),
    }, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    annotation_hash = hashlib.sha256(json.dumps(annotation_content, ensure_ascii=True,
                                               separators=(",", ":")).encode("utf-8")).hexdigest()
    return ReviewSnapshot(snapshot_id=digest[:32], content_hash=digest, units=units,
                          annotation_hash=annotation_hash, annotation_version=2,
                          issues=list(dict.fromkeys(issues)), captured_at=capture.captured_at)