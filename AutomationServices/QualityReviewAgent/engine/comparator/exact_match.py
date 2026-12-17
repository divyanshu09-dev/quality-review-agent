"""Label-aligned comparator — matches rows by category-qualified labels.

Handles tables where the same sub-labels (N, Mean, Median, etc.) appear
under different category headers (Age, Weight, Height, BMI). Builds
composite keys like "age (years) > mean (sd)" to avoid false matches.
"""

import re
from dataclasses import dataclass
from typing import List, Optional, Dict, Tuple

import pandas as pd

from ..parser.schema import NormalizedTable


@dataclass
class Discrepancy:
    """A single detected mismatch between target and source tables."""
    row: int
    col: int
    target_value: Optional[str] = None
    source_value: Optional[str] = None
    discrepancy_type: str = "numeric_mismatch"
    severity: str = "high"
    message: str = ""
    source_file: str = ""

    def to_dict(self) -> dict:
        return {
            "row": self.row,
            "col": self.col,
            "target_value": self.target_value,
            "source_value": self.source_value,
            "type": self.discrepancy_type,
            "severity": self.severity,
            "message": self.message,
            "source_file": self.source_file,
        }


# Sub-labels that repeat under different categories
_STAT_SUBLABELS = {
    "n", "mean (sd)", "median", "q1, q3", "min, max",
    "mean", "sd", "se", "min", "max",
}


def compare_tables(
    target: NormalizedTable,
    source: NormalizedTable,
) -> List[Discrepancy]:
    """Compare a target table against a source table using category-qualified labels.

    Strategy:
    1. Walk both tables and assign each row a composite key: "category > label"
       (or just "label" if it's a unique top-level row like "Male", "Female").
    2. Build a lookup from source composite keys to values.
    3. For each target row, find the matching source row and compare values.

    Args:
        target: The CSR/target table (what we're reviewing).
        source: The source/reference table (ground truth).

    Returns:
        List of Discrepancy objects for each mismatch found.
    """
    discrepancies: List[Discrepancy] = []

    target_df = target.data
    source_df = source.data

    if target_df.empty or source_df.empty:
        return discrepancies

    # Build keyed rows for both tables
    source_keyed = _build_keyed_rows(source_df)
    target_keyed = _build_keyed_rows(target_df)

    # Compare
    for (composite_key, target_row_idx, target_row) in target_keyed:
        if composite_key not in source_keyed:
            continue

        source_row_idx, source_row = source_keyed[composite_key]

        # Compare value columns (skip label column 0)
        for col_idx in range(1, len(target_row)):
            target_val = target_row.iloc[col_idx]
            target_val_str = _to_str(target_val)

            if col_idx < len(source_row):
                source_val = source_row.iloc[col_idx]
                source_val_str = _to_str(source_val)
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
                ))

    return discrepancies


def _build_keyed_rows(df: pd.DataFrame) -> Dict | List:
    """Build composite keys for each row in the DataFrame.

    Returns two things:
    - For target: list of (composite_key, row_idx, row_series)
    - For source: dict of composite_key -> (row_idx, row_series)

    A row is a "category header" if:
    - It has no value (column 1 is empty/None)
    - Its label is not a known stat sub-label

    Sub-labels get prefixed with their parent category:
    "age (years) > mean (sd)"
    """
    rows_with_keys: List[Tuple[str, int, pd.Series]] = []
    current_category = ""

    for idx in range(len(df)):
        row = df.iloc[idx]
        label = _to_str(row.iloc[0])
        if not label:
            continue

        normalized = _normalize_label(label)
        has_value = _row_has_value(row)

        # Determine if this is a category header
        if not has_value and normalized not in _STAT_SUBLABELS:
            current_category = normalized
            # Category headers themselves can be compared (e.g. race categories with counts)
            composite_key = normalized
        elif normalized in _STAT_SUBLABELS and current_category:
            # This is a sub-label under a category
            composite_key = f"{current_category} > {normalized}"
        else:
            # Standalone row with a value (e.g. "Male   0", "Female   20 (100.0%)")
            if current_category:
                composite_key = f"{current_category} > {normalized}"
            else:
                composite_key = normalized

        rows_with_keys.append((composite_key, idx, row))

    # Return as dict for source lookup
    # (caller will use differently for target vs source)
    return rows_with_keys


def _build_keyed_rows(df: pd.DataFrame):
    """Overloaded: returns list for iteration AND we'll convert to dict externally."""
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


def compare_tables(
    target: NormalizedTable,
    source: NormalizedTable,
) -> List[Discrepancy]:
    """Compare tables using category-qualified label matching."""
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
                ))

    return discrepancies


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
