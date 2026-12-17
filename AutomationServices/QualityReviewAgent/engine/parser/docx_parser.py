"""DOCX document extraction using python-docx.

Extracts tables, figures, text references, and abbreviations from Word documents,
normalizing them into the NormalizedDocument schema.

Backward-compatible: parse_docx() still returns List[NormalizedTable] for
existing comparison endpoints. Use parse_docx_document() for full extraction.
"""

import re
from pathlib import Path
from typing import List, Optional, Union

import pandas as pd
from docx import Document

from .schema import (
    Abbreviation,
    NormalizedDocument,
    NormalizedFigure,
    NormalizedTable,
    TextReference,
)

# Non-breaking space Word uses in caption labels: "Table\xa014.1\t: Title"
_NBSP = "\xa0"

# Caption paragraph pattern — matches "Table 14.1:" or "Figure 2." with \xa0 or space
_CAPTION_RE = re.compile(
    r"^(Table|Figure)[" + _NBSP + r"\s]+([\d\.]+)\.?\s*[\t:]?\s*(.*)",
    re.IGNORECASE,
)

# In-text reference pattern — matches "Table 14.1" or "Figure 2" anywhere in body text
_REF_RE = re.compile(
    r"\b(Table|Figure)[" + _NBSP + r"\s]+([\d\.]+)",
    re.IGNORECASE,
)

# Abbreviation definition — "AE = Adverse Event" or "AE: Adverse Event"
_ABBREV_RE = re.compile(r"([A-Z][A-Z\d\-/]{0,15})\s*[=:]\s*([^;=]{2,80})")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_docx(filepath: Union[str, Path]) -> List[NormalizedTable]:
    """Backward-compatible entry point — returns only the tables from the document."""
    return parse_docx_document(filepath).tables


def parse_docx_document(filepath: Union[str, Path]) -> NormalizedDocument:
    """Parse a DOCX file into a full NormalizedDocument.

    Walks the document body in order, extracting:
    - Tables (NormalizedTable, with ID taken from the preceding Caption paragraph)
    - Figures (NormalizedFigure, from Caption paragraphs)
    - Text references (TextReference, from Table/Figure mentions in body paragraphs)
    - Abbreviations (Abbreviation, from the LIST OF ABBREVIATIONS section
      and from Table Footer footnote paragraphs throughout the document)

    Args:
        filepath: Path to the DOCX file.

    Returns:
        NormalizedDocument containing all extracted entities.
    """
    filepath = Path(filepath)
    doc = Document(str(filepath))
    body = doc.element.body

    # Build element → python-docx object maps so we can look up style/text
    # after iterating the raw XML children in document order.
    para_by_el = {p._element: p for p in doc.paragraphs}
    table_by_el = {t._element: t for t in doc.tables}

    tables: List[NormalizedTable] = []
    figures: List[NormalizedFigure] = []
    text_references: List[TextReference] = []
    abbreviations: List[Abbreviation] = []
    body_text_parts: List[str] = []

    current_section: str = ""
    in_abbrev_section: bool = False
    pending_caption: Optional[dict] = None  # caption seen just before a table element

    for child in body:
        if child in para_by_el:
            para = para_by_el[child]
            text = para.text.strip()
            style = para.style.name if para.style else ""

            if not text:
                continue

            # --- Track current section heading ---
            if "Heading 1" in style:
                current_section = text
                in_abbrev_section = "ABBREVIATION" in text.upper()
                continue
            if "Heading" in style:
                current_section = text
                continue

            # --- Caption paragraph → table or figure metadata ---
            if style == "Caption":
                m = _CAPTION_RE.match(text)
                if m:
                    entity_type = m.group(1).lower()
                    eid = m.group(2)
                    title = m.group(3).strip(": \t")
                    display_id = "%s %s" % (m.group(1).capitalize(), eid)
                    if entity_type == "figure":
                        figures.append(NormalizedFigure(
                            id=display_id,
                            title=title,
                            caption=text,
                        ))
                        pending_caption = None
                    else:
                        pending_caption = {
                            "id": display_id,
                            "title": title,
                        }
                continue

            # --- Abbreviation sources ---
            if in_abbrev_section or style == "Table Footer":
                origin = current_section if current_section else style
                abbreviations.extend(_parse_abbrev_line(text, origin))
                if in_abbrev_section:
                    continue  # skip text-ref scan inside the abbreviations section

            # --- Body text references and full-text accumulation ---
            text_references.extend(_extract_text_references(text, current_section))
            body_text_parts.append(text)

        elif child in table_by_el:
            nt = _extract_normalized_table(table_by_el[child], filepath, pending_caption)
            tables.append(nt)
            pending_caption = None

    # Deduplicate abbreviations — keep first definition encountered per term
    seen: set = set()
    unique_abbrevs: List[Abbreviation] = []
    for a in abbreviations:
        if a.term not in seen:
            seen.add(a.term)
            unique_abbrevs.append(a)

    return NormalizedDocument(
        source_id=filepath.name,
        tables=tables,
        figures=figures,
        text_references=text_references,
        abbreviations=unique_abbrevs,
        body_text=" ".join(body_text_parts),
    )


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _extract_normalized_table(
    table,
    filepath: Path,
    caption: Optional[dict],
) -> NormalizedTable:
    """Convert a python-docx Table into a NormalizedTable."""
    rows_data = []
    for row in table.rows:
        row_cells = [
            "\n".join(p.text.strip() for p in cell.paragraphs).strip()
            for cell in row.cells
        ]
        rows_data.append(row_cells)

    if not rows_data:
        return NormalizedTable(
            id=caption["id"] if caption else "",
            title=caption["title"] if caption else "",
            source_id=filepath.name,
        )

    headers = rows_data[0]
    data_rows = rows_data[1:] if len(rows_data) > 1 else []

    if data_rows:
        max_cols = max(len(headers), max(len(r) for r in data_rows))
        headers = headers + [""] * (max_cols - len(headers))
        data_rows = [r + [""] * (max_cols - len(r)) for r in data_rows]
        df = pd.DataFrame(data_rows, columns=headers)
    else:
        df = pd.DataFrame(columns=headers)

    df = _clean_dataframe(df)

    return NormalizedTable(
        id=caption["id"] if caption else "",
        title=caption["title"] if caption else "",
        source_id=filepath.name,
        column_headers=list(df.columns),
        data=df,
        footnotes=[],
        page_number=None,
    )


def _parse_abbrev_line(text: str, origin: str = "") -> List[Abbreviation]:
    """Extract abbreviation definitions from a line of text.

    Handles semicolon-separated format: "AE = Adverse Event; SAE = Serious AE"
    Skips template placeholder entries like "A1", "A2".
    """
    results = []
    for segment in re.split(r";\s*", text):
        m = _ABBREV_RE.match(segment.strip())
        if m:
            term = m.group(1).strip()
            definition = m.group(2).strip().rstrip(".")
            if re.match(r"^A\d+$", term):  # skip template placeholders
                continue
            results.append(Abbreviation(term=term, definition=definition, first_mention=origin))
    return results


def _extract_text_references(text: str, section: str) -> List[TextReference]:
    """Find all Table/Figure citations in a body text paragraph."""
    refs = []
    for m in _REF_RE.finditer(text):
        entity_type = m.group(1).lower()
        eid = m.group(2)
        display_id = "%s %s" % (m.group(1).capitalize(), eid)
        refs.append(TextReference(
            entity=display_id,
            entity_type=entity_type,
            claim=text,
            section=section,
        ))
    return refs


def _clean_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Clean extracted DataFrame."""
    # pandas 1.1 has applymap; newer pandas also supports DataFrame.map.
    if hasattr(df, "map"):
        df = df.map(lambda x: x.strip() if isinstance(x, str) else x)
    else:
        df = df.applymap(lambda x: x.strip() if isinstance(x, str) else x)
    df = df.replace("", None)
    df = df.dropna(how="all").reset_index(drop=True)
    return df
