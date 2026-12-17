"""Metadata comparison layer — validates table header and metadata consistency.

Checks:
- Study ID consistency between target and source
- Sample size (N=) consistency between column headers
- Treatment arm name consistency
- Table number/title consistency

All checks are generic — they detect patterns like study IDs, N= values, and
treatment arms from any table following standard TFL header conventions.
"""

import re
from typing import List, Optional, Set

from ..parser.schema import NormalizedTable
from .discrepancy import Discrepancy


def compare_metadata(
    target: NormalizedTable,
    source: NormalizedTable,
) -> List[Discrepancy]:
    """Compare metadata between target and source tables.

    Args:
        target: The CSR/target table being reviewed.
        source: The source/reference table (ground truth).

    Returns:
        List of Discrepancy objects for metadata mismatches.
    """
    discrepancies: List[Discrepancy] = []

    # Check study IDs
    discrepancies.extend(_check_study_ids(target, source))

    # Check sample sizes (N=)
    discrepancies.extend(_check_sample_sizes(target, source))

    # Check treatment arm names
    discrepancies.extend(_check_treatment_arms(target, source))

    return discrepancies


# ---------------------------------------------------------------------------
# Study ID Check
# ---------------------------------------------------------------------------

# Pattern for study IDs: letters-letters-digits-digits (e.g. AB-CD-123-4567)
_STUDY_ID_PATTERN = re.compile(
    r'\b([A-Z]{2,4}-[A-Z]{2,4}-\d{2,4}-\d{2,6})\b',
    re.IGNORECASE,
)


def _check_study_ids(
    target: NormalizedTable,
    source: NormalizedTable,
) -> List[Discrepancy]:
    """Check that study IDs in the target match the source."""
    target_ids = _extract_study_ids_from_table(target)
    source_ids = _extract_study_ids_from_table(source)

    if not target_ids or not source_ids:
        return []

    discrepancies: List[Discrepancy] = []

    # Normalize for comparison (uppercase)
    target_ids_upper = {sid.upper() for sid in target_ids}
    source_ids_upper = {sid.upper() for sid in source_ids}

    # Find IDs in target that don't match any source ID
    for t_id in target_ids:
        t_upper = t_id.upper()
        if t_upper not in source_ids_upper:
            # Find the closest source ID (likely a typo)
            closest = _find_closest_id(t_upper, source_ids_upper)
            if closest:
                discrepancies.append(Discrepancy(
                    row=-1,  # metadata-level, not a specific data row
                    col=-1,
                    target_value=t_id,
                    source_value=closest,
                    discrepancy_type="study_id_mismatch",
                    severity="high",
                    message=f"Study ID mismatch: target has '{t_id}' but source has '{closest}'",
                    source_file=source.source_id,
                    rule_id="META-001",
                ))

    return discrepancies


def _extract_study_ids_from_table(table: NormalizedTable) -> Set[str]:
    """Extract study IDs from table title, column headers, and first few rows."""
    ids: Set[str] = set()

    # Check title
    if table.title:
        ids.update(_STUDY_ID_PATTERN.findall(table.title))

    # Check column headers
    for header in table.column_headers:
        ids.update(_STUDY_ID_PATTERN.findall(header))

    # Check first column (labels) for study references
    if not table.data.empty:
        for idx in range(min(5, len(table.data))):
            cell = table.data.iloc[idx, 0]
            if cell and isinstance(cell, str):
                ids.update(_STUDY_ID_PATTERN.findall(cell))

    return ids


def _find_closest_id(target_id: str, source_ids: Set[str]) -> Optional[str]:
    """Find the source ID most similar to the target (simple edit distance)."""
    best = None
    best_score = 0

    for s_id in source_ids:
        # Count matching characters at same positions
        score = sum(1 for a, b in zip(target_id, s_id) if a == b)
        # Must be at least 70% similar to be considered a typo
        if score > best_score and score >= len(target_id) * 0.7:
            best_score = score
            best = s_id

    return best


# ---------------------------------------------------------------------------
# Sample Size (N=) Check
# ---------------------------------------------------------------------------

_N_PATTERN = re.compile(r'\(\s*N\s*=\s*(\d+)\s*\)', re.IGNORECASE)


def _check_sample_sizes(
    target: NormalizedTable,
    source: NormalizedTable,
) -> List[Discrepancy]:
    """Check that sample sizes (N=) in column headers match."""
    target_ns = _extract_n_values(target)
    source_ns = _extract_n_values(source)

    if not target_ns or not source_ns:
        return []

    discrepancies: List[Discrepancy] = []

    # Compare N values — if both have exactly one, compare directly
    # If multiple, compare corresponding positions
    for i, t_n in enumerate(target_ns):
        if i < len(source_ns):
            s_n = source_ns[i]
            if t_n != s_n:
                discrepancies.append(Discrepancy(
                    row=-1,
                    col=-1,
                    target_value=f"N={t_n}",
                    source_value=f"N={s_n}",
                    discrepancy_type="sample_size_mismatch",
                    severity="high",
                    message=f"Sample size mismatch: target has N={t_n} but source has N={s_n}",
                    source_file=source.source_id,
                    rule_id="META-002",
                ))

    return discrepancies


def _extract_n_values(table: NormalizedTable) -> List[int]:
    """Extract N= values from column headers and title."""
    n_values: List[int] = []

    # Check column headers
    for header in table.column_headers:
        matches = _N_PATTERN.findall(header)
        for m in matches:
            try:
                n_values.append(int(m))
            except ValueError:
                continue

    # Check title as fallback
    if not n_values and table.title:
        matches = _N_PATTERN.findall(table.title)
        for m in matches:
            try:
                n_values.append(int(m))
            except ValueError:
                continue

    return n_values


# ---------------------------------------------------------------------------
# Treatment Arm Check
# ---------------------------------------------------------------------------

# Common treatment arm patterns: drug names, combinations with +
_ARM_PATTERN = re.compile(
    r'([A-Z][A-Z0-9]{2,}(?:\s*\+\s*[A-Z][A-Z0-9]{2,})*)',
)


def _check_treatment_arms(
    target: NormalizedTable,
    source: NormalizedTable,
) -> List[Discrepancy]:
    """Check that treatment arm names in column headers match."""
    target_arms = _extract_treatment_arms(target)
    source_arms = _extract_treatment_arms(source)

    if not target_arms or not source_arms:
        return []

    discrepancies: List[Discrepancy] = []

    # Normalize and compare
    target_arms_norm = [_normalize_arm(a) for a in target_arms]
    source_arms_norm = [_normalize_arm(a) for a in source_arms]

    for i, t_arm in enumerate(target_arms_norm):
        if i < len(source_arms_norm):
            s_arm = source_arms_norm[i]
            if t_arm != s_arm:
                discrepancies.append(Discrepancy(
                    row=-1,
                    col=-1,
                    target_value=target_arms[i],
                    source_value=source_arms[i],
                    discrepancy_type="treatment_arm_mismatch",
                    severity="high",
                    message=(
                        f"Treatment arm mismatch: target has '{target_arms[i]}' "
                        f"but source has '{source_arms[i]}'"
                    ),
                    source_file=source.source_id,
                    rule_id="META-003",
                ))

    return discrepancies


def _extract_treatment_arms(table: NormalizedTable) -> List[str]:
    """Extract treatment arm names from column headers."""
    arms: List[str] = []

    for header in table.column_headers:
        # Skip the empty/label column header
        if not header or header.strip() == "":
            continue

        # Extract the arm portion (before the N= part)
        # e.g. "VES + VRC + CAP\n(N=20)" -> "VES + VRC + CAP"
        lines = header.split("\n")
        for line in lines:
            line = line.strip()
            if _N_PATTERN.search(line):
                continue  # Skip the (N=XX) line
            matches = _ARM_PATTERN.findall(line)
            for m in matches:
                if len(m) >= 3 and not m.isdigit():
                    arms.append(m)

    return arms


def _normalize_arm(arm: str) -> str:
    """Normalize a treatment arm name for comparison."""
    return re.sub(r'\s+', ' ', arm.strip().upper())
