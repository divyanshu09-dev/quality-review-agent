"""Coverage checks that enforce full-table quality-review behavior."""

import re
from collections import defaultdict
from typing import Dict, List, Set, Tuple

import pandas as pd

from ..parser.schema import NormalizedTable
from .discrepancy import Discrepancy


def compare_coverage(target: NormalizedTable, source: NormalizedTable) -> List[Discrepancy]:
    """Check row/column coverage, aggregate mismatches, and high-impact alerts."""
    findings: List[Discrepancy] = []
    if target.data.empty or source.data.empty:
        return findings

    target_keyed = _build_keyed_rows(target.data)
    source_keyed = _build_keyed_rows(source.data)

    source_lookup: Dict[str, Tuple[int, pd.Series]] = {}
    for key, idx, row in source_keyed:
        if key not in source_lookup:
            source_lookup[key] = (idx, row)

    comparable_cells = 0
    mismatch_cells = 0
    row_total: Dict[int, int] = defaultdict(int)
    row_mismatch: Dict[int, int] = defaultdict(int)
    col_total: Dict[int, int] = defaultdict(int)
    col_mismatch: Dict[int, int] = defaultdict(int)

    missing_rows: List[str] = []
    matched_keys: Set[str] = set()

    for key, target_row_idx, target_row in target_keyed:
        if key not in source_lookup:
            missing_rows.append(key)
            continue

        matched_keys.add(key)
        _, source_row = source_lookup[key]
        max_cols = max(len(target_row), len(source_row))
        for col_idx in range(1, max_cols):
            target_val = _to_str(target_row.iloc[col_idx]) if col_idx < len(target_row) else ""
            source_val = _to_str(source_row.iloc[col_idx]) if col_idx < len(source_row) else ""

            if not target_val and not source_val:
                continue

            comparable_cells += 1
            row_total[target_row_idx] += 1
            col_total[col_idx] += 1

            if _normalize(target_val) != _normalize(source_val):
                mismatch_cells += 1
                row_mismatch[target_row_idx] += 1
                col_mismatch[col_idx] += 1

    for key, _, _ in source_keyed:
        if key not in matched_keys and key not in missing_rows:
            missing_rows.append(key)

    if missing_rows:
        findings.append(
            Discrepancy(
                row=-1,
                col=0,
                target_value=None,
                source_value=", ".join(sorted(set(missing_rows))),
                discrepancy_type="missing_row_or_section",
                severity="high",
                message="Target table is missing one or more source rows/sections.",
                source_file=source.source_id,
                rule_id="DATA-001",
            )
        )

    for row_idx, total in row_total.items():
        if total > 0 and row_mismatch[row_idx] == total:
            row_heading = _row_heading(target, row_idx)
            findings.append(
                Discrepancy(
                    row=row_idx,
                    col=0,
                    target_value=row_heading or None,
                    source_value=row_heading or None,
                    discrepancy_type="row_fully_incorrect",
                    severity="high",
                    message="Entire row is inconsistent; review row heading and all values.",
                    source_file=source.source_id,
                    rule_id="DATA-002",
                )
            )

    for col_idx, total in col_total.items():
        if total > 0 and col_mismatch[col_idx] == total:
            header = _column_heading(target, col_idx)
            findings.append(
                Discrepancy(
                    row=-1,
                    col=col_idx,
                    target_value=header or None,
                    source_value=header or None,
                    discrepancy_type="column_fully_incorrect",
                    severity="high",
                    message="Entire column is inconsistent; review column heading and all values.",
                    source_file=source.source_id,
                    rule_id="DATA-002",
                )
            )

    if comparable_cells > 0:
        mismatch_rate = mismatch_cells / comparable_cells
        if mismatch_cells >= 10 or mismatch_rate >= 0.30:
            findings.append(
                Discrepancy(
                    row=-1,
                    col=-1,
                    target_value=f"{mismatch_cells}/{comparable_cells}",
                    source_value=None,
                    discrepancy_type="table_significant_updates_required",
                    severity="high",
                    message="Significant updates are required for this table.",
                    source_file=source.source_id,
                    rule_id="DATA-003",
                )
            )

    if _is_primary_endpoint_title(target.title) and mismatch_cells > 0:
        findings.append(
            Discrepancy(
                row=-1,
                col=-1,
                target_value=target.title or None,
                source_value=source.title or None,
                discrepancy_type="primary_endpoint_issue",
                severity="high",
                message="Primary endpoint or major component table contains discrepancies.",
                source_file=source.source_id,
                rule_id="DATA-005",
            )
        )

    return findings


def _build_keyed_rows(df: pd.DataFrame) -> List[Tuple[str, int, pd.Series]]:
    rows: List[Tuple[str, int, pd.Series]] = []
    current_section = ""

    for idx in range(len(df)):
        row = df.iloc[idx]
        label = _to_str(row.iloc[0])
        if not label:
            continue

        normalized_label = _normalize(label)
        has_value = any(_to_str(row.iloc[c]) for c in range(1, len(row)))

        if not has_value:
            current_section = normalized_label
            key = normalized_label
        elif current_section:
            key = f"{current_section} > {normalized_label}"
        else:
            key = normalized_label

        rows.append((key, idx, row))

    return rows


def _row_heading(table: NormalizedTable, row_idx: int) -> str:
    if table.data.empty or row_idx < 0 or row_idx >= len(table.data):
        return ""
    return _to_str(table.data.iloc[row_idx, 0])


def _column_heading(table: NormalizedTable, col_idx: int) -> str:
    if col_idx < 0 or col_idx >= len(table.column_headers):
        return ""
    return _to_str(table.column_headers[col_idx])


def _to_str(val) -> str:
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    return str(val).strip()


def _normalize(text: str) -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"\s+", " ", text)
    return text


def _is_primary_endpoint_title(title: str) -> bool:
    normalized = _normalize(title)
    return "primary endpoint" in normalized or "major" in normalized
