"""Normalized document schema — the common representation all parsers output.

Three-layer architecture:
  Layer 1 (parsers)   — format-specific extraction → produces these dataclasses
  Layer 2 (rules)     — format-independent validation operates on these types
  Layer 3 (output)    — Word highlights, JSON API, etc.
"""

from dataclasses import dataclass, field
from typing import List, Optional

import pandas as pd


@dataclass
class NormalizedTable:
    """A single table extracted from a document.

    Attributes:
        id: Display label as it appears in the document (e.g. "Table 14.1").
        title: Full caption/title string.
        source_id: Filename or file-level identifier (e.g. "Table 15.10.3.1.pdf").
        column_headers: List of column header strings.
        data: pandas DataFrame containing the cell values.
        footnotes: List of footnote strings found below the table.
        page_number: Page number where the table was found (1-indexed).
    """
    id: str = ""
    title: str = ""
    source_id: str = ""
    column_headers: List[str] = field(default_factory=list)
    data: pd.DataFrame = field(default_factory=pd.DataFrame)
    footnotes: List[str] = field(default_factory=list)
    page_number: Optional[int] = None

    def to_dict(self) -> dict:
        """Serialize to a JSON-compatible dictionary."""
        return {
            "id": self.id,
            "title": self.title,
            "source_id": self.source_id,
            "column_headers": self.column_headers,
            "data": self.data.to_dict(orient="records"),
            "footnotes": self.footnotes,
            "page_number": self.page_number,
        }

    @property
    def shape(self) -> tuple:
        return self.data.shape


@dataclass
class NormalizedFigure:
    """A single figure extracted from a document.

    Attributes:
        id: Display label as it appears in the document (e.g. "Figure 2").
        title: Figure title string.
        caption: Full caption text beneath the figure.
        page_number: Page number where the figure was found (1-indexed).
    """
    id: str = ""
    title: str = ""
    caption: str = ""
    page_number: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "caption": self.caption,
            "page_number": self.page_number,
        }


@dataclass
class TextReference:
    """A mention of a table or figure found in the document body text.

    Used by TF-001 (coverage) and TF-002 (claim accuracy).

    Attributes:
        entity: The label being referenced (e.g. "Table 14.1", "Figure 2").
        entity_type: "table" or "figure".
        claim: The full sentence or phrase containing the reference.
        section: Section heading under which the reference was found.
        page_number: Page number of the reference (1-indexed).
    """
    entity: str = ""
    entity_type: str = "table"  # "table" | "figure"
    claim: str = ""
    section: str = ""
    page_number: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "entity": self.entity,
            "entity_type": self.entity_type,
            "claim": self.claim,
            "section": self.section,
            "page_number": self.page_number,
        }


@dataclass
class Abbreviation:
    """An abbreviation definition extracted from the document.

    Used by TS-004 (abbreviation coverage).

    Attributes:
        term: The abbreviated form (e.g. "AE").
        definition: The expanded form (e.g. "Adverse Event").
        first_mention: Section or location where first defined/used.
        page_number: Page number of the definition (1-indexed).
    """
    term: str = ""
    definition: str = ""
    first_mention: str = ""
    page_number: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "term": self.term,
            "definition": self.definition,
            "first_mention": self.first_mention,
            "page_number": self.page_number,
        }


@dataclass
class NormalizedDocument:
    """Full document representation output by Layer 1 parsers.

    Rule functions (Layer 2) operate exclusively on this type — they never
    touch raw files. This is the stable contract between extraction and validation.

    Attributes:
        source_id: Filename or document identifier.
        tables: All tables extracted from the document.
        figures: All figures extracted from the document.
        text_references: All table/figure mentions found in the body text.
        abbreviations: All abbreviation definitions found in the document.
    """
    source_id: str = ""
    tables: List[NormalizedTable] = field(default_factory=list)
    figures: List[NormalizedFigure] = field(default_factory=list)
    text_references: List[TextReference] = field(default_factory=list)
    abbreviations: List[Abbreviation] = field(default_factory=list)
    body_text: str = ""  # concatenated body paragraph text for abbreviation scanning

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "tables": [t.to_dict() for t in self.tables],
            "figures": [f.to_dict() for f in self.figures],
            "text_references": [r.to_dict() for r in self.text_references],
            "abbreviations": [a.to_dict() for a in self.abbreviations],
            "body_text": self.body_text,
        }
