"""Target object discovery in CSR DOCX documents.

Table-first strategy: every <w:tbl> in the document body is a potential
verifiable table.  For each table, the paragraphs following it are
scanned for a 'Source:' line.  If found, references are extracted for
downstream diff.  If not, the table is emitted without source references
and flagged for manual review by the analysis layer.

No caption parsing, no TOC filtering, no layout-table heuristics.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Union

from docx import Document

from .schemas import ObjectType, SourceReference
from .source_discovery import extract_source_references

# A paragraph that introduces source citations.
_SOURCE_RE = re.compile(
    r"^\s*(?:Document\s+)?Sources?\s*[:\u2013\u2014\-]\s*(.+)",
    re.IGNORECASE,
)


@dataclass
class TargetObject:
    """A CSR object discovered in the target document, pre-comparison."""
    object_id: str
    object_type: ObjectType
    title: str = ""
    table_index: Optional[int] = None
    grid: List[List[str]] = field(default_factory=list)
    caption_text: str = ""
    source_line_text: str = ""
    source_references: List[SourceReference] = field(default_factory=list)
    confidence: float = 1.0


def _cell_text(cell) -> str:
    return "\n".join(p.text for p in cell.paragraphs).strip()


def _table_grid(table) -> List[List[str]]:
    return [[_cell_text(c) for c in row.cells] for row in table.rows]


def parse_csr_docx(filepath: Union[str, Path]) -> List[TargetObject]:
    """Discover all tables in a CSR DOCX and pair with source citations.

    Every <w:tbl> is a candidate.  Paragraphs after it are scanned for a
    Source: line until the next <w:tbl> or end-of-document.  Tables with
    a source get diffed; tables without are flagged for manual review.
    """
    doc = Document(str(filepath))
    body = doc.element.body
    table_by_el = {t._element: t for t in doc.tables}
    para_by_el = {p._element: p for p in doc.paragraphs}

    objects: List[TargetObject] = []
    pending: Optional[dict] = None
    table_seq = 0

    for child in body.iterchildren():
        tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag

        if tag == "tbl":
            # New table — flush any pending table that never got a Source line
            if pending is not None:
                objects.append(_flush(pending, table_by_el))
            table_seq += 1
            pending = {"seq": table_seq, "element": child}

        elif tag == "p" and pending is not None:
            para = para_by_el.get(child)
            text = para.text.strip() if para else ""
            if not text:
                continue
            if _SOURCE_RE.match(text):
                refs = extract_source_references(text)
                grid = (
                    _table_grid(table_by_el[pending["element"]])
                    if pending["element"] in table_by_el
                    else []
                )
                objects.append(TargetObject(
                    object_id=f"table-{pending['seq']}",
                    object_type=ObjectType.TABLE,
                    table_index=pending["seq"] - 1,
                    grid=grid,
                    source_line_text=text,
                    source_references=refs,
                    confidence=1.0 if refs else 0.5,
                ))
                pending = None

    # Trailing table with no source after it
    if pending is not None:
        objects.append(_flush(pending, table_by_el))

    return objects


def _flush(pending: dict, table_by_el: dict) -> TargetObject:
    """Emit a table that had no Source: line after it."""
    grid = (
        _table_grid(table_by_el[pending["element"]])
        if pending["element"] in table_by_el
        else []
    )
    return TargetObject(
        object_id=f"table-{pending['seq']}",
        object_type=ObjectType.TABLE,
        table_index=pending["seq"] - 1,
        grid=grid,
        confidence=0.8,
    )
