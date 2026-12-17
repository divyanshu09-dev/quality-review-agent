"""Checklist rule catalog for Christina's quality-review requirements."""

from typing import List


CHECKLIST_RULES: List[dict] = [
    {"rule_id": "META-001", "category": "Metadata", "description": "Study ID in target must match source", "implemented": True},
    {"rule_id": "META-002", "category": "Metadata", "description": "Sample size (N=) in headers must match source", "implemented": True},
    {"rule_id": "META-003", "category": "Metadata", "description": "Treatment arm names in headers must match source", "implemented": True},
    {"rule_id": "DATA-001", "category": "Data Cells", "description": "Perform 100% quality review for all TFL data cells", "implemented": True},
    {"rule_id": "DATA-002", "category": "Data Cells", "description": "If entire row/column is incorrect, comment on heading", "implemented": True},
    {"rule_id": "DATA-003", "category": "Data Cells", "description": "Alert when significant updates are needed in one table", "implemented": True},
    {"rule_id": "DATA-004", "category": "Data Cells", "description": "Alert when multiple tables require updates", "implemented": True},
    {"rule_id": "DATA-005", "category": "Data Cells", "description": "Alert when primary endpoint/major component has issue", "implemented": True},
    {"rule_id": "TITLE-001", "category": "Title/Headings/Footnotes", "description": "Perform QR of table title", "implemented": True},
    {"rule_id": "TITLE-002", "category": "Title/Headings/Footnotes", "description": "Verify population is correct in table title", "implemented": True},
    {"rule_id": "HEAD-001", "category": "Title/Headings/Footnotes", "description": "Perform QR of column headings", "implemented": True},
    {"rule_id": "HEAD-002", "category": "Title/Headings/Footnotes", "description": "Perform QR of row headings", "implemented": True},
    {"rule_id": "HEAD-003", "category": "Title/Headings/Footnotes", "description": "Verify N= values are correct in row headings", "implemented": True},
    {"rule_id": "FOOT-001", "category": "Title/Headings/Footnotes", "description": "Perform QR of footnotes", "implemented": True},
    {"rule_id": "FOOT-002", "category": "Title/Headings/Footnotes", "description": "Ensure footnotes are consistent and complete", "implemented": True},
    {"rule_id": "FOOT-003", "category": "Title/Headings/Footnotes", "description": "Ensure abbreviations in table are defined in footnotes (except PK)", "implemented": True},
    {"rule_id": "FOOT-004", "category": "Title/Headings/Footnotes", "description": "If abbreviation is first defined under table/figure, ensure also defined in main text", "implemented": True},
    {"rule_id": "TEXT-001", "category": "Text", "description": "Verify text references against available source documents", "implemented": True},
    {"rule_id": "TEXT-002", "category": "Text", "description": "Ensure text is supported by in-text tables/figures/TFLs", "implemented": True},
    {"rule_id": "TEXT-003", "category": "Text", "description": "Flag mismatches between text citations and source docs", "implemented": True},
    {"rule_id": "TEXT-004", "category": "Text", "description": "Identify when additional TFL/data source is needed", "implemented": True},
    {"rule_id": "TEXT-005", "category": "Text", "description": "Ensure appropriate data sources are cited in text", "implemented": True},
    {"rule_id": "TF-001", "category": "Tables and Figures", "description": "Ensure in-text tables and figures are consistent with text", "implemented": True},
    {"rule_id": "TF-002", "category": "Tables and Figures", "description": "Verify all source tables/figures are referenced in text", "implemented": True},
    {"rule_id": "TF-003", "category": "Tables and Figures", "description": "Check table/figure numbering and flag concerns", "implemented": True},
]


def get_checklist_rules() -> List[dict]:
    """Return checklist rules for API clients and test assertions."""
    return CHECKLIST_RULES
