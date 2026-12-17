"""Numeric comparison layer — cell-by-cell value matching using category-qualified labels.

Handles tables where the same sub-labels (N, Mean, Median, etc.) appear
under different category headers (Age, Weight, Height, BMI). Builds
composite keys like "age (years) > mean (sd)" to avoid false matches.
"""

import re
from typing import List, Optional, Dict, Tuple

import pandas as pd

from ..parser.schema import NormalizedTable
from .discrepancy import Discrepancy


# Sub-labels that repeat under different categories
_STAT_SUBLABELS = {
    "n", "mean (sd)", "median", "q1, q3", "min, max",
    "mean", "sd", "se", "min", "max",
}


def compare_numeric(
    target: NormalizedTable,
    source: NormalizedTable,
) -> List[Discrepancy]:
    """Compare tables using category-qualified label matching.

    Args:
        target: The CSR/target table being reviewed.
        source: The source/reference table (ground truth).

    Returns:
        List of Discrepancy objects for numeric/value mismatches.
    """
    discrepancies: List[Discrepancy] = []

    target_df = target.data
    source_df = source.data

    if target_df.empty or source_df.empty:
        return discrepancies

    # Build keyed rows
    target_keyed = _build_keyed_rows(target_df)
    source_keyed_list = _build_keyed_rows(source_df)

    # Convert source to dict (first occurrence wins)
    source_lookup: Dict[str, Tuple[int, pd.Series]] = {}
    for (key, idx, row) in source_keyed_list:
        if key not in source_lookup:
            source_lookup[key] = (idx, row)

    # Compare each target row against source
    for (composite_key, target_row_idx, target_row) in target_keyed:
        if composite_key not in source_lookup:
            continue

        source_row_idx, source_row = source_lookup[composite_key]

        # Compare value columns (skip label column 0)
        for col_idx in range(1, len(target_row)):
            target_val_str = _to_str(target_row.iloc[col_idx])

            if col_idx < len(source_row):
                source_val_str = _to_str(source_row.iloc[col_idx])
            else:
                source_val_str = ""

            if not target_val_str and not source_val_str:
                continue

            mismatch = _compare_values(target_val_str, source_val_str)
            if mismatch:
                discrepancies.append(Discrepancy(
                    row=target_row_idx,
                    col=col_idx,
                    target_value=target_val_str or None,
                    source_value=source_val_str or None,
                    discrepancy_type=mismatch["type"],
                    severity=mismatch["severity"],
                    message=mismatch["message"],
                    source_file=source.source_id,
                    rule_id="DATA-001",
                ))

    return discrepancies


def _build_keyed_rows(df: pd.DataFrame) -> List[Tuple[str, int, pd.Series]]:
    """Build composite keys for each row in the DataFrame."""
    rows_with_keys: List[Tuple[str, int, pd.Series]] = []
    current_category = ""

    for idx in range(len(df)):
        row = df.iloc[idx]
        label = _to_str(row.iloc[0])
        if not label:
            continue

        normalized = _normalize_label(label)
        has_value = _row_has_value(row)

        if not has_value and normalized not in _STAT_SUBLABELS:
            current_category = normalized
            composite_key = normalized
        elif normalized in _STAT_SUBLABELS and current_category:
            composite_key = f"{current_category} > {normalized}"
        else:
            if current_category:
                composite_key = f"{current_category} > {normalized}"
            else:
                composite_key = normalized

        rows_with_keys.append((composite_key, idx, row))

    return rows_with_keys


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _row_has_value(row: pd.Series) -> bool:
    """Check if a row has any non-empty value beyond column 0."""
    for i in range(1, len(row)):
        val = _to_str(row.iloc[i])
        if val:
            return True
    return False


def _to_str(val) -> str:
    """Convert a cell value to string, handling None/NaN."""
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    return str(val).strip()


def _normalize_label(label: str) -> str:
    """Normalize a row label for matching."""
    label = label.strip().lower()
    label = re.sub(r"\s+", " ", label)
    label = re.sub(r"[,;:]$", "", label)
    return label


def _compare_values(target_val: str, source_val: str) -> Optional[dict]:
    """Compare two cell values and return mismatch info if different."""
    t_norm = re.sub(r"\s+", " ", target_val.strip())
    s_norm = re.sub(r"\s+", " ", source_val.strip())

    if t_norm == s_norm:
        return None
    if t_norm.lower() == s_norm.lower():
        return None

    # Numeric comparison
    t_nums = _extract_all_numbers(t_norm)
    s_nums = _extract_all_numbers(s_norm)

    if t_nums and s_nums:
        if t_nums == s_nums:
            return None  # Same numbers, different formatting
        return {
            "type": "numeric_mismatch",
            "severity": "high",
            "message": f"Value mismatch: target='{target_val}', source='{source_val}'",
        }

    if target_val and not source_val:
        return {
            "type": "extra_in_target",
            "severity": "medium",
            "message": f"Value '{target_val}' in target but not in source",
        }
    if source_val and not target_val:
        return {
            "type": "missing_in_target",
            "severity": "high",
            "message": f"Value '{source_val}' in source but missing in target",
        }

    if t_norm.lower() != s_norm.lower():
        return {
            "type": "text_mismatch",
            "severity": "medium",
            "message": f"Text mismatch: target='{target_val}', source='{source_val}'",
        }

    return None


def _extract_all_numbers(text: str) -> List[float]:
    """Extract all numeric values from a string."""
    matches = re.findall(r"[\-]?[0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?", text)
    results = []
    for m in matches:
        try:
            results.append(float(m.replace(",", "")))
        except ValueError:
            continue
    return results
