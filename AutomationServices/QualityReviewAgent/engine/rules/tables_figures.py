"""Rules: Tables and Figures (TF-*)

TF-001  Every table and figure must be cited at least once in the document text.
TF-003  Table numbers and figure numbers must each be in ascending order with no
        duplicates.
"""

import re
from typing import List, Optional, Tuple

from ..parser.schema import NormalizedDocument
from .registry import rule
from .violation import RuleViolation

# Non-breaking space used by Word in IDs and caption labels
_NBSP = "\xa0"


def _normalize_id(s: str) -> str:
    """Normalize an entity ID for comparison.

    Replaces non-breaking spaces, collapses whitespace, strips trailing periods.
    E.g. "Table\xa014.1." → "Table 14.1"
    """
    return re.sub(r"\s+", " ", s.replace(_NBSP, " ")).strip().rstrip(".")


def _parse_numeric_key(display_id: str) -> Optional[Tuple[int, ...]]:
    """Extract a sortable numeric tuple from an entity ID.

    "Table 14.1"   → (14, 1)
    "Table 14.1.1" → (14, 1, 1)
    "Figure 2"     → (2,)
    Returns None if no numeric part is found.
    """
    m = re.search(r"[\d\.]+$", display_id.strip())
    if not m:
        return None
    try:
        return tuple(int(p) for p in m.group().strip(".").split(".") if p)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# TF-001 — Reference coverage
# ---------------------------------------------------------------------------

@rule("TF-001", "Tables and Figures", severity="high")
def check_reference_coverage(doc: NormalizedDocument) -> List[RuleViolation]:
    """Every table and figure must be cited at least once in the document text."""
    referenced = {_normalize_id(ref.entity) for ref in doc.text_references}
    violations: List[RuleViolation] = []

    for table in doc.tables:
        if not table.id:
            continue
        if _normalize_id(table.id) not in referenced:
            violations.append(RuleViolation(
                rule_id="TF-001",
                category="Tables and Figures",
                severity="high",
                message="%s has no in-text citation" % table.id,
                entity=table.id,
                location=table.title,
                page_number=table.page_number,
            ))

    for figure in doc.figures:
        if not figure.id:
            continue
        if _normalize_id(figure.id) not in referenced:
            violations.append(RuleViolation(
                rule_id="TF-001",
                category="Tables and Figures",
                severity="high",
                message="%s has no in-text citation" % figure.id,
                entity=figure.id,
                location=figure.title,
                page_number=figure.page_number,
            ))

    return violations


# ---------------------------------------------------------------------------
# TF-003 — Numbering consistency
# ---------------------------------------------------------------------------

@rule("TF-003", "Tables and Figures", severity="medium")
def check_numbering_consistency(doc: NormalizedDocument) -> List[RuleViolation]:
    """Table numbers and figure numbers must each be in ascending order with no duplicates."""
    violations: List[RuleViolation] = []

    def _check_sequence(items, label: str):
        keyed = []
        for item in items:
            if not item.id:
                continue
            key = _parse_numeric_key(item.id)
            if key is not None:
                keyed.append((item.id, key))

        # Check for duplicates
        seen: dict = {}
        for display_id, key in keyed:
            norm = _normalize_id(display_id)
            if key in seen:
                violations.append(RuleViolation(
                    rule_id="TF-003",
                    category="Tables and Figures",
                    severity="medium",
                    message="Duplicate %s number: %s appears more than once" % (label, display_id),
                    entity=display_id,
                ))
            else:
                seen[key] = norm

        # Check ascending order
        prev_key: Optional[Tuple[int, ...]] = None
        prev_id: str = ""
        for display_id, key in keyed:
            if prev_key is not None and key < prev_key:
                violations.append(RuleViolation(
                    rule_id="TF-003",
                    category="Tables and Figures",
                    severity="medium",
                    message="%s appears after %s — numbering is not sequential" % (display_id, prev_id),
                    entity=display_id,
                ))
            prev_key = key
            prev_id = display_id

    _check_sequence(doc.tables, "table")
    _check_sequence(doc.figures, "figure")

    return violations
