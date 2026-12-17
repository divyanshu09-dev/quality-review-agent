"""Generic source-grounded grid diffing.

Compares a target table (from the CSR) against a source grid (ground truth)
and emits structured Findings. There is no rule registry here: the engine
aligns rows by label, columns by header, and classifies each cell-level
difference by what the normalized values reveal (numeric, percentage,
precision, sample size, text, missing/extra).
"""

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .normalizer import (
    NormalizedCell,
    normalize_cell,
    normalize_for_match,
    normalize_label,
)
from .schemas import (
    Finding,
    FindingCategory,
    Location,
    ObjectType,
    Severity,
)

_FUZZY_LABEL_THRESHOLD = 0.90
_FUZZY_HEADER_THRESHOLD = 0.85

# Labels with similarity >= this are considered matching (no finding)
_LABEL_PASS_THRESHOLD = 0.95
# Labels between _LABEL_MISMATCH_LOW and _LABEL_PASS_THRESHOLD → TEXT_MISMATCH
_LABEL_MISMATCH_LOW = 0.70

# Common numbers that appear in virtually every TFL (suppress from mismatch reports)
_COMMON_NUMBERS = frozenset({"0", "1", "2", "3", "100"})

# Statistical descriptor labels that appear under many categories.
# When these appear as extra_row, it's almost always because category context
# differs between CSR and source — not a real defect.
_STAT_DESCRIPTOR_LABELS = frozenset({
    "n", "mean", "mean (sd)", "sd", "median", "min, max", "min max",
    "q1, q3", "q1 q3", "min", "max", "se", "cv", "cv%", "cv (%)",
    "geometric mean", "geometric mean (cv%)", "geo mean", "geo mean (cv%)",
})


@dataclass
class GridRow:
    original_index: int          # row index in the original grid (incl. header row)
    label: str                   # raw first-cell text
    key: str                     # category-qualified alignment key
    cells: List[NormalizedCell]
    is_category: bool            # label-only row (no data values)


@dataclass
class GridView:
    """A parsed grid prepared for alignment: header row + keyed data rows."""
    headers: List[NormalizedCell] = field(default_factory=list)
    rows: List[GridRow] = field(default_factory=list)

    @classmethod
    def from_grid(
        cls,
        grid: List[List[str]],
        category_labels: Optional[set] = None,
    ) -> "GridView":
        """Parse a grid into keyed rows.

        A label-only row (no data values) is normally a category header.
        That is ambiguous for the target side: a data row whose value is
        *missing* looks identical. When category_labels is given (taken
        from the source, which is ground truth), a label-only row is only
        treated as a category if the source agrees — otherwise it stays a
        data row so the missing value gets reported instead of derailing
        the alignment of every row beneath it.
        """
        if not grid:
            return cls()
        headers = [normalize_cell(h) for h in grid[0]]
        rows: List[GridRow] = []
        current_category = ""
        for i, raw_row in enumerate(grid[1:], start=1):
            cells = [normalize_cell(c) for c in raw_row]
            label = cells[0].original if cells else ""
            label_norm = normalize_label(label)
            if not label_norm and not any(not c.is_empty for c in cells):
                continue
            has_values = any(not c.is_empty for c in cells[1:])
            is_category = not has_values and bool(label_norm)
            if is_category and category_labels is not None:
                is_category = label_norm in category_labels
            if is_category:
                current_category = label_norm
                key = label_norm
            elif current_category and label_norm:
                key = f"{current_category} > {label_norm}"
            else:
                key = label_norm
            rows.append(GridRow(
                original_index=i,
                label=label,
                key=key,
                cells=cells,
                is_category=is_category,
            ))
        return cls(headers=headers, rows=rows)


@dataclass
class DiffContext:
    """Identity of the comparison, stamped onto every finding."""
    object_id: str
    object_type: ObjectType
    source_reference: str
    source_file: str
    table_index: Optional[int]
    confidence: float = 1.0  # extraction confidence of the weaker side
    strict_alignment: bool = False
    compared_cells: Set[Tuple[int, int]] = field(default_factory=set)


def diff_grids(
    target_grid: List[List[str]],
    source_grid: List[List[str]],
    ctx: DiffContext,
) -> List[Finding]:
    """Compare target grid against source grid and return findings."""
    source = GridView.from_grid(source_grid)
    source_categories = {r.key for r in source.rows if r.is_category}
    target = GridView.from_grid(target_grid, category_labels=source_categories)
    findings: List[Finding] = []

    col_map = _align_columns(target, source, ctx, findings)
    row_pairs = _align_rows(target, source, ctx, findings)

    for t_row, s_row, row_confidence in row_pairs:
        ctx.compared_cells.add((t_row.original_index, 0))
        findings.extend(_compare_row_labels(t_row, s_row, ctx, row_confidence))
        for t_col, s_col in col_map:
            t_cell = t_row.cells[t_col] if t_col < len(t_row.cells) else normalize_cell("")
            s_cell = s_row.cells[s_col] if s_col < len(s_row.cells) else normalize_cell("")
            if t_col < len(t_row.cells):
                ctx.compared_cells.add((t_row.original_index, t_col))
            finding = _compare_cells(t_cell, s_cell, t_row, t_col, ctx, row_confidence)
            if finding:
                finding.source_location = Location(
                    kind="table_cell", row=s_row.original_index, col=s_col,
                    description=ctx.source_file,
                )
                finding.explanation += (
                    f" CSR row: {t_row.label}; source row: {s_row.label}."
                    f" CSR column: {target.headers[t_col].original}; source column: {source.headers[s_col].original}."
                )
                findings.append(finding)

    ctx.compared_cells.update((0, target_col) for target_col, source_col in col_map)
    if target.headers and source.headers and normalize_for_match(target.headers[0].original) == normalize_for_match(source.headers[0].original):
        ctx.compared_cells.add((0, 0))
    return findings


# ---------------------------------------------------------------------------
# Content-based diffing (no grid alignment required)
# ---------------------------------------------------------------------------

_NUM_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(%?)")


def _normalize_number(value: str) -> str:
    """Canonical form of a numeric string: strip trailing zeros after decimal."""
    value = value.strip()
    try:
        f = float(value)
        # Preserve integer vs decimal distinction
        if '.' in value:
            return f"{f:.10f}".rstrip('0').rstrip('.')
        return str(int(f))
    except ValueError:
        return value.lower()


def _build_source_index(source_content) -> Tuple[Set[str], Set[str], Set[str]]:
    """Build normalized and exact lookup sets from source ContentItems.

    Returns (number_norms, percentage_norms, exact_forms) where:
    - number_norms: normalized values of all numbers/sample sizes
    - percentage_norms: normalized values of all percentages
    - exact_forms: exact raw strings of all numeric items (for precision checking)
    """
    numbers: Set[str] = set()
    percentages: Set[str] = set()
    exact_forms: Set[str] = set()
    for item in source_content:
        norm = _normalize_number(item.text)
        exact_forms.add(item.text.strip())
        if item.item_type == "percentage":
            percentages.add(norm)
        elif item.item_type in ("number", "sample_size"):
            numbers.add(norm)
    return numbers, percentages, exact_forms


def diff_content(
    target_grid: List[List[str]],
    source_content,  # List[ContentItem] from pdf_extractor
    ctx: DiffContext,
) -> List[Finding]:
    """Compare every numeric/percentage cell in the target grid against
    the flat content extracted from the source PDF.

    No row/column alignment required. For each data cell in the target:
    - Extract all numbers and percentages from the cell text.
    - If value not in source at all → numeric/percentage mismatch.
    - If normalized value matches but exact form differs → precision mismatch.
      e.g. target has '75' but source only has '75.0' → precision defect.

    This avoids all false positives from grid misalignment.
    """
    source_numbers, source_percentages, source_exact = _build_source_index(source_content)
    findings: List[Finding] = []
    # Deduplicate: only one finding per (row, col, value) triple
    reported: Set[tuple] = set()

    for row_i, row in enumerate(target_grid):
        if row_i == 0:
            continue  # skip header row
        for col_i, raw_cell in enumerate(row):
            raw_cell = raw_cell.strip()
            if not raw_cell:
                continue

            for match in _NUM_RE.finditer(raw_cell):
                value_str = match.group(1)
                is_pct = bool(match.group(2))
                norm = _normalize_number(value_str)
                key = (row_i, col_i, norm, is_pct)
                if key in reported:
                    continue

                location = Location(
                    kind="table_cell",
                    table_index=ctx.table_index,
                    row=row_i,
                    col=col_i,
                )

                if is_pct:
                    if norm not in source_percentages:
                        reported.add(key)
                        findings.append(_finding(
                            ctx,
                            category=FindingCategory.PERCENTAGE_MISMATCH,
                            severity=Severity.ERROR,
                            target_value=raw_cell,
                            message=f"Percentage {value_str}% not found in source PDF.",
                            explanation="This percentage appears in the CSR table but was not found in the source TFL PDF.",
                            target_location=location,
                            confidence=round(0.9 * ctx.confidence, 2),
                            suggested_action="Verify this percentage against the source TFL.",
                        ))
                    elif value_str not in source_exact:
                        # Value exists but with different precision (e.g. '75' vs '75.0')
                        reported.add(key)
                        findings.append(_finding(
                            ctx,
                            category=FindingCategory.PRECISION_MISMATCH,
                            severity=Severity.INFO,
                            target_value=raw_cell,
                            message=f"Percentage precision differs: target '{value_str}%' not in source exact forms.",
                            explanation="The numeric value matches the source but the decimal precision differs — the source may report this as a different number of decimal places.",
                            target_location=location,
                            confidence=round(0.85 * ctx.confidence, 2),
                            suggested_action="Check the decimal precision of this percentage against the source TFL.",
                        ))
                else:
                    if norm not in source_numbers and norm not in source_percentages:
                        reported.add(key)
                        findings.append(_finding(
                            ctx,
                            category=FindingCategory.NUMERIC_MISMATCH,
                            severity=Severity.ERROR,
                            target_value=raw_cell,
                            message=f"Value {value_str} not found in source PDF.",
                            explanation="This numeric value appears in the CSR table but was not found in the source TFL PDF.",
                            target_location=location,
                            confidence=round(0.9 * ctx.confidence, 2),
                            suggested_action="Verify this value against the source TFL.",
                        ))
                    elif value_str not in source_exact:
                        # Value exists but with different precision (e.g. '75' vs '75.0')
                        reported.add(key)
                        findings.append(_finding(
                            ctx,
                            category=FindingCategory.PRECISION_MISMATCH,
                            severity=Severity.INFO,
                            target_value=raw_cell,
                            message=f"Value precision differs: target '{value_str}' not in source exact forms.",
                            explanation="The numeric value matches the source but the decimal precision differs — the source may report this with a trailing '.0' or different decimal places.",
                            target_location=location,
                            confidence=round(0.85 * ctx.confidence, 2),
                            suggested_action="Check the decimal precision of this value against the source TFL.",
                        ))

    return findings


# ---------------------------------------------------------------------------
# Column alignment
# ---------------------------------------------------------------------------

def _align_columns(
    target: GridView,
    source: GridView,
    ctx: DiffContext,
    findings: List[Finding],
) -> List[Tuple[int, int]]:
    """Map target column index → source column index.

    Column 0 is always the label column. Value columns are matched by
    normalized header text, falling back to position when both tables
    have the same number of value columns.
    """
    if ctx.strict_alignment:
        return _align_columns_strict(target, source, ctx, findings)

    t_headers = [normalize_for_match(h.original) for h in target.headers]
    s_headers = [normalize_for_match(h.original) for h in source.headers]

    # Also build N=-stripped versions for tolerant matching
    _n_strip_re = re.compile(r"\(?\s*n\s*=\s*\d+\s*\)?")
    t_headers_stripped = [_n_strip_re.sub("", h).strip() for h in t_headers]
    s_headers_stripped = [_n_strip_re.sub("", h).strip() for h in s_headers]

    n_t = len(t_headers)
    n_s = len(s_headers)

    if n_t == 0 or n_s == 0:
        n = min(n_t or n_s, n_s or n_t)
        return [(i, i) for i in range(1, n)]

    # Fast path: single data column on both sides — always pair them
    # but still check for sample size differences in the header.
    if n_t == 2 and n_s == 2:
        # Both have exactly 1 data column (col 0 = labels)
        # Check sample size in headers before returning
        t_ns = target.headers[1].n_values if len(target.headers) > 1 else []
        s_ns = source.headers[1].n_values if len(source.headers) > 1 else []
        if t_ns and s_ns and t_ns != s_ns:
            findings.append(_finding(
                ctx,
                category=FindingCategory.SAMPLE_SIZE_MISMATCH,
                severity=Severity.CRITICAL,
                target_value=target.headers[1].original,
                source_value=source.headers[1].original,
                message=f"Sample size mismatch in column header: target N={t_ns} vs source N={s_ns}.",
                explanation="The N= value in the column heading does not match the source TFL.",
                target_location=Location(kind="table_cell", table_index=ctx.table_index, row=0, col=1),
                confidence=round(0.95 * ctx.confidence, 2),
                suggested_action="Update the column heading N to match the source.",
            ))
        return [(1, 1)]

    pairs: List[Tuple[int, int]] = []
    used_source = set()

    # Pass 1: exact normalized header match (including N=-stripped versions).
    for ti in range(1, n_t):
        for si in range(1, n_s):
            if si in used_source:
                continue
            # Match on full normalized OR N=-stripped versions
            if t_headers[ti] and (
                t_headers[ti] == s_headers[si]
                or (t_headers_stripped[ti] and t_headers_stripped[ti] == s_headers_stripped[si])
            ):
                pairs.append((ti, si))
                used_source.add(si)
                break
            # Also match if one contains the other (multi-line header artifacts)
            if t_headers[ti] and s_headers[si]:
                if t_headers[ti] in s_headers[si] or s_headers[si] in t_headers[ti]:
                    pairs.append((ti, si))
                    used_source.add(si)
                    break
    # Pass 2: fuzzy header match for leftovers.
    matched_t = {p[0] for p in pairs}
    for ti in range(1, n_t):
        if ti in matched_t or not t_headers[ti]:
            continue
        best_si, best_ratio = None, 0.0
        for si in range(1, n_s):
            if si in used_source or not s_headers[si]:
                continue
            ratio = difflib.SequenceMatcher(None, t_headers[ti], s_headers[si]).ratio()
            if ratio > best_ratio:
                best_si, best_ratio = si, ratio
        if best_si is not None and best_ratio >= _FUZZY_HEADER_THRESHOLD:
            pairs.append((ti, best_si))
            used_source.add(best_si)
            matched_t.add(ti)
            findings.append(_finding(
                ctx,
                category=FindingCategory.HEADER_MISMATCH,
                severity=Severity.WARNING,
                target_value=target.headers[ti].original,
                source_value=source.headers[best_si].original,
                message=f"Column header differs from source: '{target.headers[ti].original}' vs '{source.headers[best_si].original}'.",
                explanation="Headers were similar enough to compare the columns, but the wording does not match the source exactly.",
                target_location=Location(kind="table_cell", table_index=ctx.table_index, row=0, col=ti),
                confidence=round(best_ratio * ctx.confidence, 2),
                suggested_action="Align the column heading text with the source TFL.",
            ))

    # Positional fallback: same number of value columns, nothing matched.
    if not pairs and n_t == n_s:
        for ti in range(1, n_t):
            pairs.append((ti, ti))
            if t_headers[ti] != s_headers[ti]:
                findings.append(_finding(
                    ctx,
                    category=FindingCategory.HEADER_MISMATCH,
                    severity=Severity.WARNING,
                    target_value=target.headers[ti].original,
                    source_value=source.headers[ti].original,
                    message=f"Column header differs from source at position {ti + 1}.",
                    explanation="Columns were compared by position because no headers matched.",
                    target_location=Location(kind="table_cell", table_index=ctx.table_index, row=0, col=ti),
                    confidence=round(0.6 * ctx.confidence, 2),
                    suggested_action="Verify the column order and heading text against the source TFL.",
                ))

    matched_t = {p[0] for p in pairs}
    matched_s = {p[1] for p in pairs}

    for ti in range(1, n_t):
        if ti not in matched_t and t_headers[ti]:
            findings.append(_finding(
                ctx,
                category=FindingCategory.EXTRA_COLUMN,
                severity=Severity.WARNING,
                target_value=target.headers[ti].original,
                message=f"Column '{target.headers[ti].original}' is not present in the source.",
                explanation="No source column matched this header, so its values could not be verified.",
                target_location=Location(kind="table_cell", table_index=ctx.table_index, row=0, col=ti),
                confidence=round(0.8 * ctx.confidence, 2),
                suggested_action="Check whether this column belongs in the table or its header is misspelled.",
            ))
    for si in range(1, n_s):
        if si not in matched_s and s_headers[si]:
            findings.append(_finding(
                ctx,
                category=FindingCategory.MISSING_COLUMN,
                severity=Severity.WARNING,
                source_value=source.headers[si].original,
                message=f"Source column '{source.headers[si].original}' is not present in the target table.",
                explanation="The source TFL contains a column that does not appear in the CSR table.",
                confidence=round(0.8 * ctx.confidence, 2),
                suggested_action="Confirm whether this column was intentionally omitted from the in-text table.",
            ))

    # Sample size check on matched headers (N=xx in the column header).
    for ti, si in pairs:
        t_ns = target.headers[ti].n_values if ti < len(target.headers) else []
        s_ns = source.headers[si].n_values if si < len(source.headers) else []
        if t_ns and s_ns and t_ns != s_ns:
            findings.append(_finding(
                ctx,
                category=FindingCategory.SAMPLE_SIZE_MISMATCH,
                severity=Severity.CRITICAL,
                target_value=target.headers[ti].original,
                source_value=source.headers[si].original,
                message=f"Sample size mismatch in column header: target N={t_ns} vs source N={s_ns}.",
                explanation="The N= value in the column heading does not match the source TFL.",
                target_location=Location(kind="table_cell", table_index=ctx.table_index, row=0, col=ti),
                confidence=round(0.95 * ctx.confidence, 2),
                suggested_action="Update the column heading N to match the source.",
            ))

    return sorted(pairs)


def _align_columns_strict(target, source, ctx, findings):
    sample_size = re.compile(r"\(?\s*n\s*=\s*[\d,]+\s*\)?")
    target_keys = [normalize_for_match(sample_size.sub("", normalize_for_match(header.original))) for header in target.headers]
    source_keys = [normalize_for_match(sample_size.sub("", normalize_for_match(header.original))) for header in source.headers]
    target_counts = Counter(target_keys[1:])
    source_counts = Counter(source_keys[1:])
    pairs = []
    for target_col, key in enumerate(target_keys[1:], start=1):
        if key and target_counts[key] == 1 and source_counts[key] == 1:
            source_col = source_keys.index(key, 1)
            pairs.append((target_col, source_col))
            target_header = target.headers[target_col]
            source_header = source.headers[source_col]
            if target_header.n_values != source_header.n_values:
                findings.append(_finding(
                    ctx, category=FindingCategory.SAMPLE_SIZE_MISMATCH, severity=Severity.CRITICAL,
                    target_value=target_header.original, source_value=source_header.original,
                    message="Sample size differs or is missing in the matched column heading.",
                    explanation="Treatment headings matched, but their N= annotations did not.",
                    target_location=Location(kind="table_cell", table_index=ctx.table_index, row=0, col=target_col),
                    source_location=Location(kind="table_cell", row=0, col=source_col, description=ctx.source_file),
                    suggested_action="Verify the population and denominator against the source TFL.",
                ))
        else:
            findings.append(_finding(
                ctx, category=FindingCategory.ALIGNMENT_ISSUE, severity=Severity.WARNING,
                target_value=target.headers[target_col].original,
                message=f"Column {target_col + 1} has no unique matching source heading; values not verified.",
                explanation="Columns are not paired by position when treatment or population identity is uncertain.",
                target_location=Location(kind="table_cell", table_index=ctx.table_index, row=0, col=target_col),
                suggested_action="Compare this column with the source TFL manually.",
            ))
    matched_source = {source_col for target_col, source_col in pairs}
    for source_col in range(1, len(source.headers)):
        if source_col not in matched_source:
            findings.append(_finding(
                ctx, category=FindingCategory.MISSING_COLUMN, severity=Severity.INFO,
                source_value=source.headers[source_col].original,
                message="A source column was not matched to the CSR table.",
                explanation="A condensed CSR table may intentionally omit source columns.",
                source_location=Location(kind="table_cell", row=0, col=source_col, description=ctx.source_file),
                suggested_action="Confirm that the omission is intentional.",
            ))
    return pairs


# ---------------------------------------------------------------------------
# Row alignment
# ---------------------------------------------------------------------------

def _align_rows(
    target: GridView,
    source: GridView,
    ctx: DiffContext,
    findings: List[Finding],
) -> List[Tuple[GridRow, GridRow, float]]:
    """Pair target rows with source rows by alignment key, then fuzzily.

    Returns (target_row, source_row, confidence) pairs and appends
    missing/extra row findings for whatever could not be paired.
    """
    source_by_key: Dict[str, GridRow] = {}
    for r in source.rows:
        source_by_key.setdefault(r.key, r)
    source_key_counts = Counter(row.key for row in source.rows)
    target_key_counts = Counter(row.key for row in target.rows)

    pairs: List[Tuple[GridRow, GridRow, float]] = []
    unmatched_target: List[GridRow] = []
    used_source_ids = set()

    for t_row in target.rows:
        s_row = source_by_key.get(t_row.key)
        if ctx.strict_alignment and (source_key_counts[t_row.key] != 1 or target_key_counts[t_row.key] != 1):
            s_row = None
        if s_row is not None and id(s_row) not in used_source_ids:
            pairs.append((t_row, s_row, 1.0))
            used_source_ids.add(id(s_row))
        else:
            unmatched_target.append(t_row)

    # Fuzzy pass — catches typos and minor label rewording.
    remaining_source = [r for r in source.rows if id(r) not in used_source_ids]
    still_unmatched: List[GridRow] = []
    for t_row in unmatched_target:
        if ctx.strict_alignment:
            still_unmatched.append(t_row)
            continue
        best, best_ratio = None, 0.0
        for s_row in remaining_source:
            if id(s_row) in used_source_ids:
                continue
            ratio = difflib.SequenceMatcher(None, t_row.key, s_row.key).ratio()
            if ratio > best_ratio:
                best, best_ratio = s_row, ratio
        if best is not None and best_ratio >= _FUZZY_LABEL_THRESHOLD:
            pairs.append((t_row, best, best_ratio))
            used_source_ids.add(id(best))
        else:
            still_unmatched.append(t_row)

    # Unmatched target data rows = rows the source cannot verify.
    # Suppress findings for structural/category-like rows (no numeric data).
    for t_row in still_unmatched:
        if ctx.strict_alignment:
            findings.append(_finding(
                ctx, category=FindingCategory.ALIGNMENT_ISSUE, severity=Severity.WARNING,
                target_value=t_row.label,
                message=f"Row '{t_row.label}' has no unique contextual source match; values not verified.",
                explanation="Duplicate labels, different categories, or renamed rows require manual verification.",
                target_location=Location(kind="table_cell", table_index=ctx.table_index, row=t_row.original_index, col=0),
                suggested_action="Check this row within the correct source section and population.",
            ))
            continue
        if t_row.is_category:
            continue
        # Suppress rows that have no numeric values (likely section headers
        # or grouping rows that the CSR added for readability)
        has_numeric = any(
            cell.numbers for cell in t_row.cells[1:]
        ) if len(t_row.cells) > 1 else False
        if not has_numeric:
            continue  # structural row — suppress

        # Suppress common statistical descriptor labels (N, Mean, Median, etc.)
        # that failed alignment due to category-key context differences
        label_norm = normalize_for_match(t_row.label)
        if label_norm in _STAT_DESCRIPTOR_LABELS:
            continue  # common stat row under different category — suppress

        findings.append(_finding(
            ctx,
            category=FindingCategory.EXTRA_ROW,
            severity=Severity.INFO,
            target_value=t_row.label,
            message=f"Row '{t_row.label}' has no matching row in the source.",
            explanation="No source row label aligned with this row, so its values could not be verified. "
                        "It may be misaligned, renamed, or not part of the source table.",
            target_location=Location(kind="table_cell", table_index=ctx.table_index, row=t_row.original_index, col=0),
            confidence=round(0.6 * ctx.confidence, 2),
            suggested_action="Check the row label against the source TFL.",
        ))

    # Unmatched source data rows = content missing from the target.
    for s_row in source.rows:
        if id(s_row) in used_source_ids or s_row.is_category:
            continue
        findings.append(_finding(
            ctx,
            category=FindingCategory.MISSING_ROW,
            severity=Severity.INFO,
            source_value=s_row.label,
            message=f"Source row '{s_row.label}' is not present in the target table.",
            explanation="In-text tables are often condensed, so this may be intentional — "
                        "but confirm the omission was deliberate.",
            source_location=Location(kind="table_cell", row=s_row.original_index, col=0,
                                     description=ctx.source_file),
            confidence=round(0.7 * ctx.confidence, 2),
            suggested_action="Confirm this row was intentionally omitted from the in-text table.",
        ))

    # Order-preservation check among matched rows (offset/shuffle detection).
    matched_sorted_by_target = sorted(pairs, key=lambda p: p[0].original_index)
    source_sequence = [p[1].original_index for p in matched_sorted_by_target]
    if len(source_sequence) >= 3 and source_sequence != sorted(source_sequence):
        findings.append(_finding(
            ctx,
            category=FindingCategory.ALIGNMENT_ISSUE,
            severity=Severity.WARNING,
            message="Row order differs from the source table.",
            explanation="Matched rows appear in a different order than in the source TFL, "
                        "which can indicate shifted or reordered rows.",
            target_location=Location(kind="table", table_index=ctx.table_index),
            confidence=round(0.75 * ctx.confidence, 2),
            suggested_action="Compare row ordering side-by-side with the source.",
        ))

    return pairs


def _compare_row_labels(
    t_row: GridRow,
    s_row: GridRow,
    ctx: DiffContext,
    row_confidence: float,
) -> List[Finding]:
    """Check label-level details on an aligned row pair (N= mismatches, typos)."""
    findings: List[Finding] = []
    t_label_cell = t_row.cells[0] if t_row.cells else normalize_cell("")
    s_label_cell = s_row.cells[0] if s_row.cells else normalize_cell("")

    if t_label_cell.n_values and s_label_cell.n_values and t_label_cell.n_values != s_label_cell.n_values:
        findings.append(_finding(
            ctx,
            category=FindingCategory.SAMPLE_SIZE_MISMATCH,
            severity=Severity.CRITICAL,
            target_value=t_label_cell.original,
            source_value=s_label_cell.original,
            message=f"Sample size mismatch in row label: target N={t_label_cell.n_values} vs source N={s_label_cell.n_values}.",
            explanation="The N= annotation in the row label does not match the source TFL.",
            target_location=Location(kind="table_cell", table_index=ctx.table_index, row=t_row.original_index, col=0),
            confidence=round(0.95 * row_confidence * ctx.confidence, 2),
            suggested_action="Update the row label N to match the source.",
        ))
    elif row_confidence < 1.0 and normalize_for_match(t_label_cell.original) != normalize_for_match(s_label_cell.original):
        findings.append(_finding(
            ctx,
            category=FindingCategory.TEXT_MISMATCH,
            severity=Severity.WARNING,
            target_value=t_label_cell.original,
            source_value=s_label_cell.original,
            message=f"Row label wording differs from source: '{t_label_cell.original}' vs '{s_label_cell.original}'.",
            explanation="The rows were matched by similarity; the label text is not identical to the source.",
            target_location=Location(kind="table_cell", table_index=ctx.table_index, row=t_row.original_index, col=0),
            confidence=round(row_confidence * ctx.confidence, 2),
            suggested_action="Align the row label with the source TFL wording.",
        ))
    return findings


# ---------------------------------------------------------------------------
# Cell comparison
# ---------------------------------------------------------------------------

def _compare_cells(
    t_cell: NormalizedCell,
    s_cell: NormalizedCell,
    t_row: GridRow,
    t_col: int,
    ctx: DiffContext,
    row_confidence: float,
) -> Optional[Finding]:
    if t_cell.is_empty and s_cell.is_empty:
        return None
    if normalize_for_match(t_cell.original) == normalize_for_match(s_cell.original):
        return None

    # For label cells (col 0), suppress trailing footnote letter differences
    if t_col == 0:
        t_norm = normalize_for_match(t_cell.original)
        s_norm = normalize_for_match(s_cell.original)
        if len(t_norm) > 2 and t_norm[-1] in "abcde" and t_norm[:-1] == s_norm:
            return None
        if len(s_norm) > 2 and s_norm[-1] in "abcde" and s_norm[:-1] == t_norm:
            return None

    location = Location(
        kind="table_cell",
        table_index=ctx.table_index,
        row=t_row.original_index,
        col=t_col,
        description=f"row '{t_row.label}'",
    )
    base_conf = round(row_confidence * ctx.confidence, 2)

    def make(category, severity, message, explanation, action, confidence=base_conf):
        return _finding(
            ctx,
            category=category,
            severity=severity,
            target_value=t_cell.original,
            source_value=s_cell.original,
            message=message,
            explanation=explanation,
            target_location=location,
            confidence=confidence,
            suggested_action=action,
        )

    if t_cell.is_empty:
        return make(
            FindingCategory.MISSING_VALUE, Severity.ERROR,
            f"Value '{s_cell.original}' from the source is missing in the target.",
            "The source TFL has a value in this position but the CSR cell is empty.",
            "Add the missing value from the source.",
        )
    if s_cell.is_empty:
        return make(
            FindingCategory.EXTRA_VALUE, Severity.WARNING,
            f"Target value '{t_cell.original}' has no corresponding value in the source.",
            "The CSR cell has content where the source TFL is empty — it cannot be verified.",
            "Confirm where this value came from.",
        )

    t_nums, s_nums = t_cell.numbers, s_cell.numbers

    if t_nums and s_nums and len(t_nums) == len(s_nums):
        values_equal = all(a.equals_value(b) for a, b in zip(t_nums, s_nums))
        if values_equal:
            precision_diffs = [
                (a, b) for a, b in zip(t_nums, s_nums) if a.decimals != b.decimals
            ]
            if precision_diffs:
                a, b = precision_diffs[0]
                return make(
                    FindingCategory.PRECISION_MISMATCH, Severity.INFO,
                    f"Precision differs from source: target '{a.raw}' vs source '{b.raw}'.",
                    "The numbers are equal in value but reported with different decimal precision than the source.",
                    "Report the value with the same precision as the source TFL.",
                )
            # Numbers match — but if non-numeric text differs, still flag it
            # (e.g., "22 Nov 2023" vs "22 November 2023" — month name is data)
            if normalize_for_match(t_cell.original) != normalize_for_match(s_cell.original):
                return make(
                    FindingCategory.TEXT_MISMATCH, Severity.WARNING,
                    f"Text differs from source: target '{t_cell.original}' vs source '{s_cell.original}'.",
                    "The numeric values match but the surrounding text does not match the source.",
                    "Align the text with the source TFL.",
                )
            return None  # truly identical after normalization

        if t_cell.n_values and s_cell.n_values and t_cell.n_values != s_cell.n_values:
            return make(
                FindingCategory.SAMPLE_SIZE_MISMATCH, Severity.CRITICAL,
                f"Sample size mismatch: target '{t_cell.original}' vs source '{s_cell.original}'.",
                "The N= value does not match the source TFL.",
                "Update the sample size to match the source.",
                confidence=round(0.95 * base_conf, 2),
            )

        all_percent = all(n.is_percent for n in t_nums) and all(n.is_percent for n in s_nums)
        if all_percent:
            return make(
                FindingCategory.PERCENTAGE_MISMATCH, Severity.ERROR,
                f"Percentage mismatch: target '{t_cell.original}' vs source '{s_cell.original}'.",
                "The percentage does not match the source TFL.",
                "Update the percentage to match the source.",
            )
        return make(
            FindingCategory.NUMERIC_MISMATCH, Severity.ERROR,
            f"Value mismatch: target '{t_cell.original}' vs source '{s_cell.original}'.",
            "The numeric value does not match the source TFL.",
            "Update the value to match the source.",
        )

    if t_nums and s_nums and len(t_nums) != len(s_nums):
        return make(
            FindingCategory.NUMERIC_MISMATCH, Severity.ERROR,
            f"Cell content differs in structure: target '{t_cell.original}' vs source '{s_cell.original}'.",
            f"The target contains {len(t_nums)} number(s) where the source has {len(s_nums)} — "
            "part of the value may be missing or extra.",
            "Compare the full cell against the source TFL.",
        )

    return make(
        FindingCategory.TEXT_MISMATCH, Severity.WARNING,
        f"Text differs from source: target '{t_cell.original}' vs source '{s_cell.original}'.",
        "The cell text does not match the source TFL.",
        "Align the text with the source.",
    )


# ---------------------------------------------------------------------------
# Label verification (Layer 2 — catches text edits independent of grid alignment)
# ---------------------------------------------------------------------------

def diff_labels(
    target_grid: List[List[str]],
    source_grid: List[List[str]],
    ctx: DiffContext,
) -> List[Finding]:
    """Compare row labels (column 0) between target and source grids.

    Uses normalized string similarity to find text edits in row labels.
    This catches planted text changes like deletions/insertions in row labels
    that diff_content() (numbers-only) would miss.

    Similarity thresholds:
    - >= _LABEL_PASS_THRESHOLD (0.95): pass, no finding
    - _LABEL_MISMATCH_LOW (0.70) to _LABEL_PASS_THRESHOLD: TEXT_MISMATCH with ndiff
    - < _LABEL_MISMATCH_LOW: no match (likely different rows, suppress)
    """
    findings: List[Finding] = []

    # Build source label index (normalized → original)
    source_labels: Dict[str, str] = {}
    for row in source_grid[1:]:  # skip header
        if row and row[0].strip():
            key = normalize_for_match(row[0])
            if key not in source_labels:
                source_labels[key] = row[0].strip()

    for row_i, row in enumerate(target_grid):
        if row_i == 0 or not row or not row[0].strip():
            continue

        target_label = row[0].strip()
        target_norm = normalize_for_match(target_label)

        # Try exact match first
        if target_norm in source_labels:
            continue  # labels match perfectly after normalization

        # Try with trailing footnote letter stripped (e.g., "Screeneda" → "Screened")
        if len(target_norm) > 2 and target_norm[-1] in "abcde":
            stripped = target_norm[:-1]
            if stripped in source_labels:
                continue  # footnote marker, not a real edit

        # Try fuzzy match
        best_ratio = 0.0
        best_source_label = ""
        for src_norm, src_orig in source_labels.items():
            # Check prefix match (handles label truncation from grid reconstruction)
            longer = max(len(target_norm), len(src_norm))
            shorter = min(len(target_norm), len(src_norm))
            if shorter > 5 and longer > 0:
                if target_norm.startswith(src_norm) or src_norm.startswith(target_norm):
                    if shorter / longer >= 0.6:
                        # Prefix match — truncation artifact, not a real edit
                        best_ratio = 1.0
                        best_source_label = src_orig
                        break

            ratio = difflib.SequenceMatcher(None, target_norm, src_norm).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_source_label = src_orig

        if best_ratio >= _LABEL_PASS_THRESHOLD:
            continue  # close enough, no finding

        if best_ratio >= _LABEL_MISMATCH_LOW:
            # Generate character-level diff for the finding message
            diff_detail = _char_diff(target_label, best_source_label)

            findings.append(_finding(
                ctx,
                category=FindingCategory.TEXT_MISMATCH,
                severity=Severity.WARNING,
                target_value=target_label,
                source_value=best_source_label,
                message=f"Label text edited: '{target_label}' vs source '{best_source_label}'.",
                explanation=f"Character diff: {diff_detail}",
                target_location=Location(
                    kind="table_cell",
                    table_index=ctx.table_index,
                    row=row_i,
                    col=0,
                ),
                confidence=round(best_ratio * ctx.confidence, 2),
                suggested_action="Restore the label text to match the source TFL.",
            ))
        # < _LABEL_MISMATCH_LOW: likely a different row entirely, suppress

    return findings


def _char_diff(target: str, source: str) -> str:
    """Generate a concise character-level diff between two strings."""
    diff = difflib.ndiff(source, target)
    deletions = []
    insertions = []
    for ch in diff:
        if ch.startswith("- "):
            deletions.append(ch[2:])
        elif ch.startswith("+ "):
            insertions.append(ch[2:])

    parts = []
    if deletions:
        parts.append(f"-'{''.join(deletions)}'")
    if insertions:
        parts.append(f"+'{''.join(insertions)}'")
    return " ".join(parts) if parts else "(formatting difference)"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def pick_best_grid(target_grid: List[List[str]], source_grids: List[List[List[str]]]) -> Optional[List[List[str]]]:
    """When a source file yields several grids, pick the one whose row
    labels overlap the target's the most."""
    if not source_grids:
        return None
    if len(source_grids) == 1:
        return source_grids[0]

    target_keys = {r.key for r in GridView.from_grid(target_grid).rows}
    best, best_overlap = source_grids[0], -1
    for g in source_grids:
        keys = {r.key for r in GridView.from_grid(g).rows}
        overlap = len(target_keys & keys)
        if overlap > best_overlap:
            best, best_overlap = g, overlap
    return best


def _finding(
    ctx: DiffContext,
    *,
    category: FindingCategory,
    severity: Severity,
    message: str,
    explanation: str = "",
    target_value: Optional[str] = None,
    source_value: Optional[str] = None,
    target_location: Optional[Location] = None,
    source_location: Optional[Location] = None,
    confidence: float = 1.0,
    suggested_action: str = "",
) -> Finding:
    return Finding(
        finding_id="",  # assigned by analyze_service for global uniqueness
        severity=severity,
        category=category,
        object_id=ctx.object_id,
        object_type=ctx.object_type,
        source_reference=ctx.source_reference,
        target_value_original=target_value,
        source_value_original=source_value,
        target_value_normalized=normalize_for_match(target_value) if target_value else None,
        source_value_normalized=normalize_for_match(source_value) if source_value else None,
        message=message,
        explanation=explanation,
        target_location=target_location,
        source_location=source_location or Location(kind="table", description=ctx.source_file),
        confidence=min(max(confidence, 0.0), 1.0),
        suggested_action=suggested_action,
    )
