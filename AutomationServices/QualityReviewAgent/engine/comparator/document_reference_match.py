"""Document-level checks for in-text table/figure references and numbering."""

import re
from pathlib import Path
from typing import Dict, Iterable, List, Set, Tuple

from docx import Document

from .discrepancy import Discrepancy

_REF_PATTERN = re.compile(r"\b(Table|Figure)\s+(\d+(?:\.\d+)+)\b", re.IGNORECASE)


def check_document_references(target_path: Path, source_paths: Iterable[Path]) -> List[Discrepancy]:
    """Validate reference consistency between CSR text and available source artifacts."""
    findings: List[Discrepancy] = []
    if target_path.suffix.lower() != ".docx":
        return findings

    paragraphs = _load_docx_paragraphs(target_path)
    text_refs = _extract_refs_from_lines(paragraphs)
    source_refs = _extract_refs_from_files(source_paths)

    missing_in_sources = sorted(text_refs - source_refs)
    uncited_sources = sorted(source_refs - text_refs)

    if missing_in_sources:
        findings.append(
            Discrepancy(
                row=-1,
                col=-1,
                target_value=", ".join(_stringify_refs(missing_in_sources)),
                source_value=None,
                discrepancy_type="text_reference_missing_source",
                severity="high",
                message="Text cites table/figure references without matching source artifacts.",
                source_file="document",
                rule_id="TEXT-003",
            )
        )
        findings.append(
            Discrepancy(
                row=-1,
                col=-1,
                target_value=", ".join(_stringify_refs(missing_in_sources)),
                source_value=None,
                discrepancy_type="additional_source_needed",
                severity="medium",
                message="Additional TFL/data source may be required for cited references.",
                source_file="document",
                rule_id="TEXT-004",
            )
        )

    if uncited_sources:
        findings.append(
            Discrepancy(
                row=-1,
                col=-1,
                target_value=None,
                source_value=", ".join(_stringify_refs(uncited_sources)),
                discrepancy_type="source_not_cited_in_text",
                severity="medium",
                message="Some source tables/figures are not referenced in CSR text.",
                source_file="document",
                rule_id="TF-002",
            )
        )

    numbering_issues = _check_numbering_order(paragraphs)
    for issue in numbering_issues:
        findings.append(
            Discrepancy(
                row=-1,
                col=-1,
                target_value=issue,
                source_value=None,
                discrepancy_type="reference_numbering_issue",
                severity="low",
                message="Potential table/figure numbering concern in text.",
                source_file="document",
                rule_id="TF-003",
            )
        )

    if text_refs and not missing_in_sources:
        findings.append(
            Discrepancy(
                row=-1,
                col=-1,
                target_value=f"{len(text_refs)} references validated",
                source_value=None,
                discrepancy_type="text_references_validated",
                severity="low",
                message="Text table/figure references are supported by provided sources.",
                source_file="document",
                rule_id="TEXT-001",
            )
        )

    return findings


def _load_docx_paragraphs(path: Path) -> List[str]:
    doc = Document(str(path))
    return [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]


def _extract_refs_from_lines(lines: Iterable[str]) -> Set[Tuple[str, str]]:
    refs: Set[Tuple[str, str]] = set()
    for line in lines:
        for ref_type, number in _REF_PATTERN.findall(line):
            refs.add((ref_type.title(), number))
    return refs


def _extract_refs_from_files(paths: Iterable[Path]) -> Set[Tuple[str, str]]:
    refs: Set[Tuple[str, str]] = set()
    for p in paths:
        match = re.search(r"\b(Table|Figure)\s+(\d+(?:\.\d+)+)\b", p.stem, re.IGNORECASE)
        if match:
            refs.add((match.group(1).title(), match.group(2)))
    return refs


def _stringify_refs(refs: Iterable[Tuple[str, str]]) -> List[str]:
    return [f"{kind} {number}" for kind, number in refs]


def _check_numbering_order(lines: Iterable[str]) -> List[str]:
    issues: List[str] = []
    by_type: Dict[str, List[Tuple[int, ...]]] = {"Table": [], "Figure": []}

    for line in lines:
        for kind, number in _REF_PATTERN.findall(line):
            parts = tuple(int(p) for p in number.split("."))
            by_type[kind.title()].append(parts)

    for kind, seq in by_type.items():
        if not seq:
            continue
        prev = seq[0]
        seen = {prev}
        for current in seq[1:]:
            if current in seen:
                continue
            seen.add(current)
            if current < prev:
                issues.append(f"{kind} numbering appears out of order around {'.'.join(map(str, current))}")
            prev = current

    return issues
