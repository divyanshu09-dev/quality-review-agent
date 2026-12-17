"""Table structure checks for titles, headings, footnotes, and abbreviations."""

import re
from typing import Dict, List, Set

from ..parser.schema import NormalizedTable
from .discrepancy import Discrepancy

_ROW_N_PATTERN = re.compile(r"\bN\s*=\s*(\d+)\b", re.IGNORECASE)
_ABBREV_PATTERN = re.compile(r"\b[A-Z][A-Z0-9]{1,11}\b")
_PK_ABBREVS = {"PK", "AUC", "CMAX", "TMAX", "CL", "VZ", "AUCINF", "AUCLAST", "HALF"}


def compare_structure(target: NormalizedTable, source: NormalizedTable) -> List[Discrepancy]:
    """Compare table title, headers, row labels, footnotes, and abbreviation definitions."""
    results: List[Discrepancy] = []
    results.extend(_check_title(target, source))
    results.extend(_check_column_headers(target, source))
    results.extend(_check_row_headings(target, source))
    results.extend(_check_row_heading_n_values(target, source))
    results.extend(_check_footnotes(target, source))
    results.extend(_check_abbreviations_defined(target, source))
    return results


def _normalize(text: str) -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"\s+", " ", text)
    return text


def _check_title(target: NormalizedTable, source: NormalizedTable) -> List[Discrepancy]:
    findings: List[Discrepancy] = []
    if _normalize(target.title) != _normalize(source.title):
        findings.append(
            Discrepancy(
                row=-1,
                col=-1,
                target_value=target.title or None,
                source_value=source.title or None,
                discrepancy_type="title_mismatch",
                severity="medium",
                message="Table title differs from source.",
                source_file=source.source_id,
                rule_id="TITLE-001",
            )
        )

    t_pop = _extract_population_phrase(target.title)
    s_pop = _extract_population_phrase(source.title)
    if t_pop and s_pop and _normalize(t_pop) != _normalize(s_pop):
        findings.append(
            Discrepancy(
                row=-1,
                col=-1,
                target_value=t_pop,
                source_value=s_pop,
                discrepancy_type="title_population_mismatch",
                severity="high",
                message="Population phrase in table title does not match source.",
                source_file=source.source_id,
                rule_id="TITLE-002",
            )
        )
    return findings


def _extract_population_phrase(title: str) -> str:
    if not title:
        return ""
    pattern = re.compile(
        r"\b([A-Za-z][A-Za-z\- ]*(?:population|set|cohort|subjects|participants|patients))\b",
        re.IGNORECASE,
    )
    match = pattern.search(title)
    return match.group(1).strip() if match else ""


def _check_column_headers(target: NormalizedTable, source: NormalizedTable) -> List[Discrepancy]:
    findings: List[Discrepancy] = []
    max_len = max(len(target.column_headers), len(source.column_headers))
    for idx in range(max_len):
        t_head = target.column_headers[idx] if idx < len(target.column_headers) else ""
        s_head = source.column_headers[idx] if idx < len(source.column_headers) else ""
        if _normalize(t_head) != _normalize(s_head):
            findings.append(
                Discrepancy(
                    row=-1,
                    col=idx,
                    target_value=t_head or None,
                    source_value=s_head or None,
                    discrepancy_type="column_header_mismatch",
                    severity="medium",
                    message=f"Column heading mismatch at position {idx + 1}.",
                    source_file=source.source_id,
                    rule_id="HEAD-001",
                )
            )
    return findings


def _check_row_headings(target: NormalizedTable, source: NormalizedTable) -> List[Discrepancy]:
    findings: List[Discrepancy] = []
    t_labels = _extract_row_labels(target)
    s_labels = _extract_row_labels(source)
    max_len = max(len(t_labels), len(s_labels))

    for idx in range(max_len):
        t_label = t_labels[idx] if idx < len(t_labels) else ""
        s_label = s_labels[idx] if idx < len(s_labels) else ""
        if _normalize(t_label) != _normalize(s_label):
            findings.append(
                Discrepancy(
                    row=idx,
                    col=0,
                    target_value=t_label or None,
                    source_value=s_label or None,
                    discrepancy_type="row_heading_mismatch",
                    severity="medium",
                    message=f"Row heading mismatch at row {idx + 1}.",
                    source_file=source.source_id,
                    rule_id="HEAD-002",
                )
            )
    return findings


def _extract_row_labels(table: NormalizedTable) -> List[str]:
    if table.data.empty or table.data.shape[1] == 0:
        return []
    labels: List[str] = []
    for i in range(len(table.data)):
        val = table.data.iloc[i, 0]
        labels.append("" if val is None else str(val).strip())
    return labels


def _check_row_heading_n_values(target: NormalizedTable, source: NormalizedTable) -> List[Discrepancy]:
    findings: List[Discrepancy] = []
    t_map = _extract_row_n_map(target)
    s_map = _extract_row_n_map(source)

    for label, t_n in t_map.items():
        if label not in s_map:
            continue
        s_n = s_map[label]
        if t_n != s_n:
            findings.append(
                Discrepancy(
                    row=-1,
                    col=0,
                    target_value=f"{label} (N={t_n})",
                    source_value=f"{label} (N={s_n})",
                    discrepancy_type="row_heading_n_mismatch",
                    severity="high",
                    message=f"Row heading N value mismatch for '{label}'.",
                    source_file=source.source_id,
                    rule_id="HEAD-003",
                )
            )
    return findings


def _extract_row_n_map(table: NormalizedTable) -> Dict[str, int]:
    mapping: Dict[str, int] = {}
    for label in _extract_row_labels(table):
        if not label:
            continue
        match = _ROW_N_PATTERN.search(label)
        if not match:
            continue
        n_val = int(match.group(1))
        normalized_label = _ROW_N_PATTERN.sub("", label)
        normalized_label = _normalize(re.sub(r"[()]+", " ", normalized_label))
        if normalized_label:
            mapping[normalized_label] = n_val
    return mapping


def _check_footnotes(target: NormalizedTable, source: NormalizedTable) -> List[Discrepancy]:
    findings: List[Discrepancy] = []
    t_set = {_normalize(f) for f in target.footnotes if _normalize(f)}
    s_set = {_normalize(f) for f in source.footnotes if _normalize(f)}

    missing = sorted(s_set - t_set)
    extra = sorted(t_set - s_set)

    if missing:
        findings.append(
            Discrepancy(
                row=-1,
                col=-1,
                target_value=None,
                source_value="; ".join(missing),
                discrepancy_type="footnote_missing",
                severity="medium",
                message="Target table is missing footnotes found in source.",
                source_file=source.source_id,
                rule_id="FOOT-001",
            )
        )
    if extra:
        findings.append(
            Discrepancy(
                row=-1,
                col=-1,
                target_value="; ".join(extra),
                source_value=None,
                discrepancy_type="footnote_extra",
                severity="low",
                message="Target table has extra footnotes not present in source.",
                source_file=source.source_id,
                rule_id="FOOT-002",
            )
        )
    return findings


def _check_abbreviations_defined(target: NormalizedTable, source: NormalizedTable) -> List[Discrepancy]:
    findings: List[Discrepancy] = []
    abbrevs = _extract_table_abbreviations(target)
    if not abbrevs:
        return findings

    footnote_text = " ".join(target.footnotes)
    for abbr in sorted(abbrevs):
        if abbr in _PK_ABBREVS:
            continue
        if not _abbreviation_defined(footnote_text, abbr):
            findings.append(
                Discrepancy(
                    row=-1,
                    col=-1,
                    target_value=abbr,
                    source_value=None,
                    discrepancy_type="abbreviation_not_defined",
                    severity="medium",
                    message=f"Abbreviation '{abbr}' is used in table but not defined in footnotes.",
                    source_file=source.source_id,
                    rule_id="FOOT-003",
                )
            )
    return findings


def _extract_table_abbreviations(table: NormalizedTable) -> Set[str]:
    chunks: List[str] = []
    chunks.append(table.title or "")
    chunks.extend(table.column_headers or [])
    for i in range(len(table.data)):
        for j in range(min(table.data.shape[1], 2)):
            val = table.data.iloc[i, j]
            if isinstance(val, str):
                chunks.append(val)

    text = " ".join(chunks)
    return {m.group(0) for m in _ABBREV_PATTERN.finditer(text)}


def _abbreviation_defined(footnotes_text: str, abbr: str) -> bool:
    if not footnotes_text:
        return False

    patterns = [
        re.compile(rf"\b{re.escape(abbr)}\s*=\s*[^.;]+", re.IGNORECASE),
        re.compile(rf"\b{re.escape(abbr)}\b\s*[-:]\s*[^.;]+", re.IGNORECASE),
    ]
    return any(p.search(footnotes_text) for p in patterns)
