"""Pydantic models for the source-grounded analyze API.

These models are the contract between the backend pipeline and every client
(React panel, Word add-in). Findings always carry both the original and
normalized values so a reviewer can trace any flag back to the exact text.
"""

from datetime import datetime
from enum import Enum
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class FindingCategory(str, Enum):
    SOURCE_RESOLUTION = "source_resolution"
    EXTRACTION = "extraction"
    STRUCTURE = "structure"
    NUMERIC_MISMATCH = "numeric_mismatch"
    PERCENTAGE_MISMATCH = "percentage_mismatch"
    PRECISION_MISMATCH = "precision_mismatch"
    SAMPLE_SIZE_MISMATCH = "sample_size_mismatch"
    TEXT_MISMATCH = "text_mismatch"
    MISSING_VALUE = "missing_value"
    EXTRA_VALUE = "extra_value"
    MISSING_ROW = "missing_row"
    EXTRA_ROW = "extra_row"
    MISSING_COLUMN = "missing_column"
    EXTRA_COLUMN = "extra_column"
    HEADER_MISMATCH = "header_mismatch"
    ALIGNMENT_ISSUE = "alignment_issue"


class ObjectType(str, Enum):
    TABLE = "table"
    FIGURE = "figure"
    LISTING = "listing"


class Location(BaseModel):
    """Position of a value inside the target or source document.

    For DOCX targets, (table_index, row, col) address the cell in the Word
    table including the header row — exactly what Word's getCell() expects.
    """
    kind: str = "table_cell"  # table_cell | table | caption | source_line | document
    table_index: Optional[int] = None
    row: Optional[int] = None
    col: Optional[int] = None
    page: Optional[int] = None
    description: str = ""


class SourceReference(BaseModel):
    """A normalized source citation, e.g. 'Table 15.2.1.1'."""
    ref_type: ObjectType
    number: str  # e.g. "15.2.1.1"
    raw: str  # text exactly as it appeared in the document

    @property
    def display(self) -> str:
        return f"{self.ref_type.value.capitalize()} {self.number}"


class Finding(BaseModel):
    finding_id: str
    severity: Severity
    category: FindingCategory
    object_id: str = ""
    object_type: ObjectType = ObjectType.TABLE
    source_reference: str = ""
    target_value_original: Optional[str] = None
    source_value_original: Optional[str] = None
    target_value_normalized: Optional[str] = None
    source_value_normalized: Optional[str] = None
    message: str = ""
    explanation: str = ""
    target_location: Optional[Location] = None
    source_location: Optional[Location] = None
    confidence: float = 1.0
    suggested_action: str = ""
    ai_classification: Optional[str] = None


class AnalyzedObject(BaseModel):
    """A CSR object (table/figure/listing) discovered in the target document."""
    object_id: str
    object_type: ObjectType
    title: str = ""
    source_references: List[str] = Field(default_factory=list)
    resolved: bool = False
    table_index: Optional[int] = None  # index among Word body tables
    rows: int = 0
    cols: int = 0
    location: Optional[Location] = None
    extraction_confidence: float = 1.0
    findings_count: int = 0
    comparison_status: Literal["compared", "partial", "unverified"] = "unverified"
    cells_total: int = 0
    cells_compared: int = 0


class SourceMapEntry(BaseModel):
    """Mapping from a discovered source reference to a resolved file."""
    reference: str
    resolved: bool
    file_name: Optional[str] = None
    file_path: Optional[str] = None
    candidate_files: List[str] = Field(default_factory=list)
    match_quality: float = 0.0  # 1.0 exact, lower for fuzzy filename matches
    used_by_objects: List[str] = Field(default_factory=list)


class AnalyzeSummary(BaseModel):
    objects_discovered: int = 0
    sources_required: int = 0
    sources_resolved: int = 0
    sources_unresolved: int = 0
    objects_compared: int = 0
    objects_partial: int = 0
    objects_unverified: int = 0
    cells_total: int = 0
    cells_compared: int = 0
    findings_total: int = 0
    critical: int = 0
    errors: int = 0
    warnings: int = 0
    info: int = 0


class AnalyzeResponse(BaseModel):
    document_id: str
    status: str = "completed"  # completed | failed
    summary: AnalyzeSummary = Field(default_factory=AnalyzeSummary)
    objects: List[AnalyzedObject] = Field(default_factory=list)
    source_map: List[SourceMapEntry] = Field(default_factory=list)
    findings: List[Finding] = Field(default_factory=list)
    ai_layer_active: bool = False
    ai_layer_status: Literal["disabled", "skipped", "unavailable", "completed", "partial", "failed"] = "disabled"
    ai_layer_counts: dict[str, int] = Field(default_factory=dict)
    ai_layer_details: dict[str, Any] = Field(default_factory=dict)
    debug: Optional[dict] = None  # populated only when debug mode is on


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class AnalyzeRequest(BaseModel):
    """Analyze an already-uploaded document by relative path."""
    document_path: str
    debug: bool = False


class TablePayload(BaseModel):
    """One table sent from the Word add-in: raw cell values plus the
    'Source:' line found beneath it. values[0] is the header row."""
    tableIndex: int
    values: List[List[str]]
    sourceLine: str = ""
    title: str = ""


class AnalyzeTablesRequest(BaseModel):
    """Payload from the Word add-in (document not uploaded — live extraction)."""
    tables: List[TablePayload]
    source_dir: Optional[str] = None  # override source TFL directory
    debug: bool = False
    max_findings_per_object: int = Field(default=0, ge=0, le=10000)
    ai_requested: bool = False


def severity_rank(sev: Severity) -> int:
    """Sort order: critical first."""
    order = {Severity.CRITICAL: 0, Severity.ERROR: 1, Severity.WARNING: 2, Severity.INFO: 3}
    return order[sev]


class EvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WordRangeCapture(EvidenceModel):
    index: int = Field(ge=0, le=100000)
    current_text: str = Field(max_length=4000000)


class WordNoteCapture(WordRangeCapture):
    kind: Literal["footnote", "endnote"]
    ooxml: str = Field(max_length=16000000)


class WordPictureCapture(WordRangeCapture):
    image_base64: str = Field(max_length=16000000)
    alt_title: str = Field(default="", max_length=4000)
    alt_description: str = Field(default="", max_length=4000)
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class WordCapture(EvidenceModel):
    schema_version: Literal[1] = 1
    revision_policy: Literal["proposed_final"] = "proposed_final"
    body_ooxml: str = Field(min_length=1, max_length=16000000)
    current_text: str = Field(max_length=8000000)
    tables: list[WordRangeCapture] = Field(max_length=2000)
    paragraphs: list[WordRangeCapture] = Field(max_length=100000)
    notes: list[WordNoteCapture] = Field(default_factory=list, max_length=2000)
    pictures: list[WordPictureCapture] = Field(default_factory=list, max_length=2000)
    capabilities: dict[str, bool] = Field(default_factory=dict)
    captured_at: datetime | None = None


class WordAnchor(EvidenceModel):
    kind: Literal["table", "cell", "paragraph", "footnote", "endnote", "figure"]
    table_index: int | None = Field(default=None, ge=0)
    paragraph_index: int | None = Field(default=None, ge=0)
    note_index: int | None = Field(default=None, ge=0)
    picture_index: int | None = Field(default=None, ge=0)
    row: int | None = Field(default=None, ge=0)
    physical_cell: int | None = Field(default=None, ge=0)
    expected_text: str
    navigable: bool = False


class ReviewUnit(EvidenceModel):
    unit_id: str
    kind: Literal["table", "cell", "paragraph", "footnote", "endnote", "figure", "unsupported"]
    text: str
    parent_id: str | None = None
    order: int = 0
    anchor: WordAnchor | None = None
    structure: dict[str, Any] = Field(default_factory=dict)
    status: Literal["captured", "unverified"] = "captured"
    reason: str = ""


class ReviewSnapshot(EvidenceModel):
    schema_version: Literal[1] = 1
    snapshot_id: str
    content_hash: str
    annotation_hash: str = ""
    annotation_version: Literal[1, 2] = 1
    revision_policy: Literal["proposed_final"] = "proposed_final"
    captured_at: datetime | None = None
    units: list[ReviewUnit]
    issues: list[str] = Field(default_factory=list)


class SourceSpan(EvidenceModel):
    span_id: str
    page_index: int = Field(ge=0)
    block_index: int = Field(ge=0)
    line_index: int = Field(ge=0)
    text: str
    bbox: tuple[float, float, float, float]
    display_bbox: tuple[float, float, float, float]


class SourcePage(EvidenceModel):
    page_index: int = Field(ge=0)
    page_number: int = Field(ge=1)
    label: str
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    rotation: int
    crop_box: tuple[float, float, float, float]
    rotation_matrix: tuple[float, float, float, float, float, float]
    spans: list[SourceSpan]
    status: Literal["captured", "unverified"]
    reason: str = ""


class SourceEvidence(EvidenceModel):
    asset_id: str
    content_hash: str
    file_name: str
    method: Literal["pymupdf-spans-v1"] = "pymupdf-spans-v1"
    pages: list[SourcePage]
