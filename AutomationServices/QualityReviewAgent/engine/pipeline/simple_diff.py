"""Simple exhaustive diff engine.

Compares every cell in a target table (from CSR) against its aligned
source table. Flags ALL differences:
  - Numeric: exact value mismatch
  - Text: case-insensitive mismatch

No suppression, no thresholds, no heuristics.
The reviewer dismisses false positives in the add-in.
"""

import re
from typing import List, Optional

from .normalizer import normalize_text, normalize_for_match, NormalizedCell, normalize_cell
from .pdf_extractor import ContentItem, ExtractedSource
from .schemas import (
    Finding,
    FindingCategory,
    Location,
    ObjectType,
    Severity,
)


# ---------------------------------------------------------------------------
# Numeric extraction
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(
    r"(?<![.\w])([<>]=?\s*)?([-+]?\d{1,3}(?:,\d{3})*|\d+)(\.\d+)?(\s*%)?(?![.\w])"
)


def _extract_numbers(text: str) -> List[str]:
    """Extract all numeric tokens from text as normalized strings."""
    results = []
    for m in _NUMBER_RE.finditer(text):
        comp = (m.group(1) or "").strip()
        integer_part = m.group(2).replace(",", "")
        decimal_part = m.group(3) or ""
        pct = "%" if m.group(4) else ""
        token = f"{comp}{integer_part}{decimal_part}{pct}"
        results.append(token)
    return results


# ---------------------------------------------------------------------------
# Grid-based simple diff (when source has a reconstructed grid)
# ---------------------------------------------------------------------------

def simple_diff_grids(
    target_grid: List[List[str]],
    source_grid: List[List[str]],
    object_id: str,
    object_type: ObjectType,
    source_reference: str,
    source_file: str,
    table_index: Optional[int],
) -> List[Finding]:
    """Cell-by-cell diff of target vs source grid.

    Compares row-by-row, col-by-col. If grids differ in size, flags
    missing/extra rows and columns, then compares the overlap.
    """
    findings: List[Finding] = []
    finding_counter = [0]

    def _make_finding(
        category: FindingCategory,
        severity: Severity,
        message: str,
        row: Optional[int] = None,
        col: Optional[int] = None,
        target_val: Optional[str] = None,
        source_val: Optional[str] = None,
    ) -> Finding:
        finding_counter[0] += 1
        return Finding(
            finding_id=f"SD-{finding_counter[0]:04d}",
            severity=severity,
            category=category,
            object_id=object_id,
            object_type=object_type,
            source_reference=source_reference,
            target_value_original=target_val,
            source_value_original=source_val,
            target_value_normalized=normalize_for_match(target_val) if target_val else None,
            source_value_normalized=normalize_for_match(source_val) if source_val else None,
            message=message,
            explanation=f"Difference found comparing target against {source_file}.",
            target_location=Location(
                kind="table_cell",
                table_index=table_index,
                row=row,
                col=col,
            ) if row is not None else Location(kind="table", table_index=table_index),
            confidence=1.0,
            suggested_action="Verify against source TFL.",
        )

    # Determine overlap dimensions
    t_rows = len(target_grid)
    s_rows = len(source_grid)
    overlap_rows = min(t_rows, s_rows)

    # Compare overlapping cells
    for row_idx in range(overlap_rows):
        t_row = target_grid[row_idx]
        s_row = source_grid[row_idx]
        overlap_cols = min(len(t_row), len(s_row))

        for col_idx in range(overlap_cols):
            t_val = t_row[col_idx]
            s_val = s_row[col_idx]

            diff = _compare_cell_values(t_val, s_val)
            if diff:
                findings.append(_make_finding(
                    category=diff["category"],
                    severity=diff["severity"],
                    message=diff["message"],
                    row=row_idx,
                    col=col_idx,
                    target_val=t_val,
                    source_val=s_val,
                ))

        # Extra columns in target
        for col_idx in range(overlap_cols, len(t_row)):
            val = t_row[col_idx].strip()
            if val:
                findings.append(_make_finding(
                    category=FindingCategory.EXTRA_VALUE,
                    severity=Severity.WARNING,
                    message=f"Extra value in target col {col_idx}: \"{val}\"",
                    row=row_idx,
                    col=col_idx,
                    target_val=val,
                ))

        # Missing columns (source has more)
        for col_idx in range(overlap_cols, len(s_row)):
            val = s_row[col_idx].strip()
            if val:
                findings.append(_make_finding(
                    category=FindingCategory.MISSING_VALUE,
                    severity=Severity.ERROR,
                    message=f"Missing value from source col {col_idx}: \"{val}\"",
                    row=row_idx,
                    col=overlap_cols - 1 if overlap_cols > 0 else 0,
                    source_val=val,
                ))

    # Extra rows in target
    for row_idx in range(overlap_rows, t_rows):
        row_text = " | ".join(c.strip() for c in target_grid[row_idx] if c.strip())
        if row_text:
            findings.append(_make_finding(
                category=FindingCategory.EXTRA_ROW,
                severity=Severity.WARNING,
                message=f"Extra row {row_idx} in target: \"{row_text[:80]}\"",
                row=row_idx,
                col=0,
                target_val=row_text[:120],
            ))

    # Missing rows (source has more)
    for row_idx in range(overlap_rows, s_rows):
        row_text = " | ".join(c.strip() for c in source_grid[row_idx] if c.strip())
        if row_text:
            findings.append(_make_finding(
                category=FindingCategory.MISSING_ROW,
                severity=Severity.ERROR,
                message=f"Missing row from source: \"{row_text[:80]}\"",
                row=overlap_rows - 1 if overlap_rows > 0 else 0,
                col=0,
                source_val=row_text[:120],
            ))

    return findings


# ---------------------------------------------------------------------------
# Content-based simple diff (when source has no grid, only flat content)
# ---------------------------------------------------------------------------

def simple_diff_content(
    target_grid: List[List[str]],
    source_content: List[ContentItem],
    object_id: str,
    object_type: ObjectType,
    source_reference: str,
    source_file: str,
    table_index: Optional[int],
) -> List[Finding]:
    """Compare target table cells against flat source content items.

    For each numeric value in the target, checks if it exists in source.
    This is a coverage check — flags values present in target but NOT in source.
    """
    findings: List[Finding] = []
    finding_counter = [0]

    # Build source number set (all numbers from source)
    source_numbers: set = set()
    source_percentages: set = set()
    source_texts: set = set()

    for item in source_content:
        if item.item_type == "percentage":
            source_percentages.add(item.text)
            source_numbers.add(item.text)
        elif item.item_type in ("number", "n_value"):
            source_numbers.add(item.text)
        elif item.item_type == "text":
            source_texts.add(normalize_for_match(item.text))

    def _make_finding(
        category: FindingCategory,
        severity: Severity,
        message: str,
        row: int,
        col: int,
        target_val: Optional[str] = None,
        source_val: Optional[str] = None,
    ) -> Finding:
        finding_counter[0] += 1
        return Finding(
            finding_id=f"SC-{finding_counter[0]:04d}",
            severity=severity,
            category=category,
            object_id=object_id,
            object_type=object_type,
            source_reference=source_reference,
            target_value_original=target_val,
            source_value_original=source_val,
            message=message,
            explanation=f"Value in target not found in source ({source_file}).",
            target_location=Location(
                kind="table_cell",
                table_index=table_index,
                row=row,
                col=col,
            ),
            confidence=0.85,
            suggested_action="Verify against source TFL.",
        )

    # Check every cell in target
    for row_idx, row in enumerate(target_grid):
        for col_idx, cell_val in enumerate(row):
            cell_val = cell_val.strip()
            if not cell_val:
                continue

            # Extract numbers from cell
            cell_numbers = _extract_numbers(cell_val)
            for num in cell_numbers:
                # Check if this number exists in source
                if num not in source_numbers:
                    findings.append(_make_finding(
                        category=FindingCategory.NUMERIC_MISMATCH,
                        severity=Severity.ERROR,
                        message=f"Numeric value \"{num}\" not found in source",
                        row=row_idx,
                        col=col_idx,
                        target_val=cell_val,
                    ))

    return findings


# ---------------------------------------------------------------------------
# Cell comparison logic
# ---------------------------------------------------------------------------

def _compare_cell_values(target: str, source: str) -> Optional[dict]:
    """Compare two cell values. Returns None if they match, or a dict with
    category/severity/message describing the difference."""
    t = target.strip()
    s = source.strip()

    # Both empty — match
    if not t and not s:
        return None

    # Target empty, source has value — missing
    if not t and s:
        return {
            "category": FindingCategory.MISSING_VALUE,
            "severity": Severity.ERROR,
            "message": f"Missing value: source has \"{s[:60]}\"",
        }

    # Target has value, source empty — extra
    if t and not s:
        return {
            "category": FindingCategory.EXTRA_VALUE,
            "severity": Severity.WARNING,
            "message": f"Extra value in target: \"{t[:60]}\"",
        }

    # Both have values — compare
    # First: numeric comparison (exact)
    t_nums = _extract_numbers(t)
    s_nums = _extract_numbers(s)

    if t_nums and s_nums:
        # If the numeric tokens differ, it's a numeric mismatch
        if t_nums != s_nums:
            return {
                "category": FindingCategory.NUMERIC_MISMATCH,
                "severity": Severity.ERROR,
                "message": f"Numeric mismatch: target \"{t[:60]}\" vs source \"{s[:60]}\"",
            }
        # Numbers match — now check if surrounding text also matches
        t_text_norm = normalize_for_match(t)
        s_text_norm = normalize_for_match(s)
        if t_text_norm == s_text_norm:
            return None  # full match
        # Numbers match but text differs — lower severity
        return {
            "category": FindingCategory.TEXT_MISMATCH,
            "severity": Severity.WARNING,
            "message": f"Text differs: target \"{t[:60]}\" vs source \"{s[:60]}\"",
        }

    # No numbers — pure text comparison (case-insensitive)
    t_norm = normalize_for_match(t)
    s_norm = normalize_for_match(s)
    if t_norm == s_norm:
        return None

    return {
        "category": FindingCategory.TEXT_MISMATCH,
        "severity": Severity.WARNING,
        "message": f"Text mismatch: target \"{t[:60]}\" vs source \"{s[:60]}\"",
    }
