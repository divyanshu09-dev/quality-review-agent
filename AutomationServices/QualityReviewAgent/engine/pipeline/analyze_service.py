"""Pipeline orchestration: parse → discover → resolve → extract → diff.

Two entry points share the same core:
    analyze_docx()   — an uploaded CSR DOCX file
    analyze_tables() — live table payloads sent by the Word add-in
"""

import asyncio
from collections import defaultdict
from functools import partial
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Union

from .csr_parser import TargetObject, parse_csr_docx
from .diff_engine import DiffContext, diff_grids
from .pdf_extractor import ExtractedSource, extract_source
from .schemas import (
    AnalyzedObject,
    AnalyzeResponse,
    AnalyzeSummary,
    AnalyzeTablesRequest,
    Finding,
    FindingCategory,
    Location,
    ObjectType,
    Severity,
    SourceReference,
    severity_rank,
)
from .slm_filter import ClassificationReport, classify_findings_with_report, is_ai_layer_enabled
from .source_discovery import extract_source_references
from .source_resolver import ResolvedSource, SourceResolver, build_source_map


def classify_for_review(findings, *, ai_requested=False):
    if not is_ai_layer_enabled() and not ai_requested:
        return ClassificationReport("disabled")
    classify = (
        partial(classify_findings_with_report, ai_requested=True)
        if ai_requested else classify_findings_with_report
    )
    try:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(classify(findings))
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(lambda: asyncio.run(classify(findings))).result()
    except Exception:
        import logging

        logging.getLogger(__name__).warning("SLM post-filter failed; retaining deterministic findings")
        for finding in findings:
            finding.ai_classification = None
        return ClassificationReport("failed")


class AnalyzeService:
    def __init__(self, source_dirs: Sequence[Path], project_root: Path):
        self.project_root = Path(project_root)
        self.resolver = SourceResolver(source_dirs)

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------

    def analyze_docx(self, docx_path: Union[str, Path], debug: bool = False, *, ai_requested: bool = False, max_objects: int = 200) -> AnalyzeResponse:
        docx_path = Path(docx_path)
        try:
            objects = parse_csr_docx(docx_path)
        except Exception as e:
            return AnalyzeResponse(
                document_id=docx_path.name,
                status="failed",
                findings=[Finding(
                    finding_id="F-0001",
                    severity=Severity.CRITICAL,
                    category=FindingCategory.EXTRACTION,
                    message=f"Could not parse the document: {e}",
                    explanation="The DOCX file could not be read. It may be corrupt or not a valid Word document.",
                    suggested_action="Re-save the document in Word and upload again.",
                )],
            )
        if len(objects) > max_objects:
            return AnalyzeResponse(document_id=docx_path.name, status="failed", findings=[Finding(
                finding_id="F-0001", severity=Severity.ERROR, category=FindingCategory.EXTRACTION,
                message=f"Document contains more than {max_objects} table structures.",
                suggested_action="Split the document into smaller review sections.",
            )])
        return self._analyze_objects(objects, document_id=docx_path.name, debug=debug, ai_requested=ai_requested)

    def analyze_tables(self, request: AnalyzeTablesRequest) -> AnalyzeResponse:
        objects: List[TargetObject] = []
        for t in request.tables:
            refs = extract_source_references(t.sourceLine) if t.sourceLine else []
            objects.append(TargetObject(
                object_id=t.title or f"table-{t.tableIndex + 1}",
                object_type=ObjectType.TABLE,
                title=t.title,
                table_index=t.tableIndex,
                grid=t.values,
                source_line_text=t.sourceLine,
                source_references=refs,
            ))
        return self._analyze_objects(
            objects,
            document_id="word-addin-session",
            debug=request.debug,
            max_findings_per_object=request.max_findings_per_object,
            ai_requested=request.ai_requested,
        )

    # ------------------------------------------------------------------
    # Core
    # ------------------------------------------------------------------

    def _analyze_objects(
        self,
        objects: List[TargetObject],
        document_id: str,
        debug: bool = False,
        max_findings_per_object: int = 0,
        ai_requested: bool = False,
    ) -> AnalyzeResponse:
        self.resolver.refresh()  # pick up files added since startup

        findings: List[Finding] = []
        analyzed: List[AnalyzedObject] = []
        ref_usage: Dict[str, List[str]] = defaultdict(list)
        resolutions: Dict[str, Optional[ResolvedSource]] = {}
        extraction_cache: Dict[Path, ExtractedSource] = {}
        debug_info: dict = {"objects": [], "extractions": {}} if debug else {}

        for obj in objects:
            obj_findings: List[Finding] = []
            compared_cells = set()
            cells_total = sum(len(row) for row in obj.grid)
            table_references = [reference for reference in obj.source_references if reference.ref_type == ObjectType.TABLE]
            if len(table_references) > 1:
                obj_findings.append(Finding(
                    finding_id="", severity=Severity.WARNING, category=FindingCategory.ALIGNMENT_ISSUE,
                    object_id=obj.object_id, object_type=obj.object_type,
                    message="Multiple source tables are cited; cell-to-source assignment requires manual verification.",
                    explanation="References are resolved, but cells are not compared against an arbitrarily selected source.",
                    target_location=Location(kind="table", table_index=obj.table_index),
                    suggested_action="Verify which cited source supplies each row and treatment column.",
                ))

            if not obj.source_references:
                obj_findings.append(self._no_source_finding(obj))
            else:
                for ref in obj.source_references:
                    display = ref.display
                    ref_usage[display].append(obj.object_id)
                    if display not in resolutions:
                        resolutions[display] = self.resolver.resolve(ref)
                    resolved = resolutions[display]

                    if resolved is None:
                        obj_findings.append(self._unresolved_finding(obj, ref))
                        continue

                    if resolved.match_quality < 1.0:
                        obj_findings.append(self._uncertain_source_finding(obj, ref, resolved))
                        continue

                    if obj.object_type == ObjectType.FIGURE or ref.ref_type != ObjectType.TABLE or not obj.grid or len(table_references) > 1:
                        continue  # resolution verified; nothing to diff

                    extracted = self._extract_cached(resolved.path, extraction_cache)
                    if debug:
                        debug_info["extractions"][str(resolved.path.name)] = {
                            "method": extracted.method,
                            "confidence": extracted.confidence,
                            "grids": extracted.grids,
                            "error": extracted.error,
                        }

                    if not extracted.ok:
                        obj_findings.append(self._extraction_failure_finding(obj, ref, resolved, extracted))
                        continue

                    if extracted.has_grid:
                        context = DiffContext(
                            object_id=obj.object_id, object_type=obj.object_type,
                            source_reference=display, source_file=resolved.path.name,
                            table_index=obj.table_index, confidence=min(obj.confidence, extracted.confidence),
                            strict_alignment=True,
                        )
                        obj_findings.extend(diff_grids(obj.grid, extracted.grids[0], context))
                        compared_cells.update(context.compared_cells)
                    else:
                        obj_findings.append(Finding(
                            finding_id="", severity=Severity.WARNING, category=FindingCategory.EXTRACTION,
                            object_id=obj.object_id, object_type=obj.object_type, source_reference=display,
                            message="Source text was extracted, but table cells could not be reconstructed; not verified.",
                            explanation="Finding a number elsewhere in a PDF does not verify its row, statistic, or treatment column.",
                            target_location=Location(kind="table", table_index=obj.table_index),
                            source_location=Location(kind="document", description=resolved.path.name),
                            suggested_action="Review the source PDF manually.",
                        ))

            if max_findings_per_object and len(obj_findings) > max_findings_per_object:
                obj_findings.sort(key=lambda f: (severity_rank(f.severity), -f.confidence))
                dropped = len(obj_findings) - max_findings_per_object
                obj_findings = obj_findings[:max_findings_per_object]
                obj_findings.append(Finding(
                    finding_id="",
                    severity=Severity.INFO,
                    category=FindingCategory.EXTRACTION,
                    object_id=obj.object_id,
                    object_type=obj.object_type,
                    message=f"{dropped} lower-priority finding(s) for this object were truncated.",
                    explanation="The finding list was capped to keep results reviewable. "
                                "Re-run with a higher cap to see everything.",
                ))

            findings.extend(obj_findings)
            analyzed.append(AnalyzedObject(
                object_id=obj.object_id,
                object_type=obj.object_type,
                title=obj.title,
                source_references=[r.display for r in obj.source_references],
                resolved=all(
                    resolutions.get(r.display) is not None
                    and resolutions[r.display].match_quality == 1.0
                    for r in obj.source_references
                ) if obj.source_references else False,
                table_index=obj.table_index,
                rows=len(obj.grid),
                cols=max((len(r) for r in obj.grid), default=0),
                location=Location(kind="table", table_index=obj.table_index)
                if obj.table_index is not None else None,
                extraction_confidence=obj.confidence,
                findings_count=len(obj_findings),
                comparison_status=("compared" if cells_total and len(compared_cells) == cells_total
                                   else "partial" if compared_cells else "unverified"),
                cells_total=cells_total,
                cells_compared=len(compared_cells),
            ))
            if debug:
                debug_info["objects"].append({
                    "object_id": obj.object_id,
                    "caption_text": obj.caption_text,
                    "source_line_text": obj.source_line_text,
                    "grid": obj.grid,
                })

        # Assign stable, ordered finding ids; sort by severity within document order.
        for i, f in enumerate(findings, start=1):
            f.finding_id = f"F-{i:04d}"

        # SLM post-filter (if AI layer enabled)
        ai_report = classify_for_review(findings, ai_requested=ai_requested)

        resolved_count = sum(1 for r in resolutions.values() if r is not None and r.match_quality == 1.0)
        summary = AnalyzeSummary(
            objects_discovered=len(objects),
            sources_required=len(resolutions),
            sources_resolved=resolved_count,
            sources_unresolved=len(resolutions) - resolved_count,
            objects_compared=sum(obj.comparison_status == "compared" for obj in analyzed),
            objects_partial=sum(obj.comparison_status == "partial" for obj in analyzed),
            objects_unverified=sum(obj.comparison_status == "unverified" for obj in analyzed),
            cells_total=sum(obj.cells_total for obj in analyzed),
            cells_compared=sum(obj.cells_compared for obj in analyzed),
            findings_total=len(findings),
            critical=sum(1 for f in findings if f.severity == Severity.CRITICAL),
            errors=sum(1 for f in findings if f.severity == Severity.ERROR),
            warnings=sum(1 for f in findings if f.severity == Severity.WARNING),
            info=sum(1 for f in findings if f.severity == Severity.INFO),
        )

        return AnalyzeResponse(
            document_id=document_id,
            status="completed",
            summary=summary,
            objects=analyzed,
            source_map=build_source_map(dict(ref_usage), resolutions, self.project_root),
            findings=findings,
            ai_layer_active=ai_report.active,
            ai_layer_status=ai_report.status,
            ai_layer_counts=ai_report.counts,
            ai_layer_details=ai_report.metadata,
            debug=debug_info if debug else None,
        )

    # ------------------------------------------------------------------
    # Finding builders
    # ------------------------------------------------------------------

    def _no_source_finding(self, obj: TargetObject) -> Finding:
        return Finding(
            finding_id="",
            severity=Severity.WARNING,
            category=FindingCategory.SOURCE_RESOLUTION,
            object_id=obj.object_id,
            object_type=obj.object_type,
            message=f"No 'Source:' reference found for {obj.object_id}.",
            explanation="Every in-text table, figure, and listing should cite its source TFL "
                        "beneath the object (e.g. 'Source: Table 15.2.1.1'). Without it, the "
                        "content cannot be verified.",
            target_location=Location(kind="table", table_index=obj.table_index),
            confidence=obj.confidence,
            suggested_action="Add a source citation below the object.",
        )

    def _unresolved_finding(self, obj: TargetObject, ref: SourceReference) -> Finding:
        return Finding(
            finding_id="",
            severity=Severity.ERROR,
            category=FindingCategory.SOURCE_RESOLUTION,
            object_id=obj.object_id,
            object_type=obj.object_type,
            source_reference=ref.display,
            target_value_original=ref.raw,
            message=f"Source '{ref.display}' could not be found in the source directory.",
            explanation="The cited source file is not present in the configured TFL directory, "
                        "so this object could not be verified.",
            target_location=Location(kind="source_line", table_index=obj.table_index),
            suggested_action="Add the source file to the TFL directory or correct the citation.",
        )

    def _uncertain_source_finding(self, obj: TargetObject, ref: SourceReference, resolved: ResolvedSource) -> Finding:
        candidates = ", ".join(path.name for path in [resolved.path, *resolved.candidates])
        return Finding(
            finding_id="",
            severity=Severity.WARNING,
            category=FindingCategory.SOURCE_RESOLUTION,
            object_id=obj.object_id,
            object_type=obj.object_type,
            source_reference=ref.display,
            message=f"Source '{ref.display}' is ambiguous or only partially matched; not verified.",
            explanation=f"No cell comparison was performed. Candidate files: {candidates}",
            target_location=Location(kind="source_line", table_index=obj.table_index),
            confidence=resolved.match_quality,
            suggested_action="Check the citation and upload one uniquely named source for this reference.",
        )

    def _extraction_failure_finding(
        self,
        obj: TargetObject,
        ref: SourceReference,
        resolved: ResolvedSource,
        extracted: ExtractedSource,
    ) -> Finding:
        return Finding(
            finding_id="",
            severity=Severity.ERROR,
            category=FindingCategory.EXTRACTION,
            object_id=obj.object_id,
            object_type=obj.object_type,
            source_reference=ref.display,
            source_value_original=resolved.path.name,
            message=f"Could not extract content from source file '{resolved.path.name}'.",
            explanation=extracted.error or "The source file produced no tabular content.",
            suggested_action="Open the source file manually to verify this object.",
        )

    # ------------------------------------------------------------------

    @staticmethod
    def _extract_cached(path: Path, cache: Dict[Path, ExtractedSource]) -> ExtractedSource:
        if path not in cache:
            cache[path] = extract_source(path)
        return cache[path]
