"""Content extraction from source TFL PDF files.

Extracts all text, numbers, and values from PDF source files for comparison
against target documents. Uses PyMuPDF for robust, layout-agnostic text extraction.

Strategy:
- Extract all raw text from each PDF page
- Parse for numbers (integers, decimals, percentages), text values
- Return flat content items (not structured table grids)
- Downstream: compare content items between source and target
  (no structural alignment, no false positives from grid mismatches)
"""

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Union

from .schemas import SourceEvidence, SourcePage, SourceSpan


@dataclass
class ContentItem:
    """A single extractable value (number, text string, etc.)."""
    text: str  # the actual value
    item_type: str  # "number", "percentage", "text", "date", etc.
    context: str = ""  # surrounding context for disambiguation
    page: int = 0  # page number in source


@dataclass
class ExtractedSource:
    """Content extracted from one source file."""
    file_path: Path
    content: List[ContentItem] = field(default_factory=list)  # extracted items
    grids: List[List[List[str]]] = field(default_factory=list)  # reconstructed grid(s)
    title: str = ""
    footnotes: List[str] = field(default_factory=list)
    raw_text: str = ""
    confidence: float = 1.0
    method: str = ""
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None and (bool(self.content) or bool(self.grids))

    @property
    def has_grid(self) -> bool:
        """Whether a structured grid was successfully reconstructed."""
        return bool(self.grids) and len(self.grids[0]) >= 2


def extract_source(filepath: Union[str, Path]) -> ExtractedSource:
    """Extract content from a PDF source file. Never raises —
    failures are reported on ExtractedSource.error.

    Attempts grid reconstruction first (monospace river detection).
    Falls back to flat content extraction if grid reconstruction fails.
    Both are always populated when possible for A/B comparison.
    """
    filepath = Path(filepath)
    ext = filepath.suffix.lower()
    try:
        if ext == ".pdf":
            return _extract_pdf(filepath)
        return ExtractedSource(file_path=filepath, error=f"Only PDF sources are supported; got {ext}")
    except Exception as e:
        return ExtractedSource(file_path=filepath, error=f"Extraction failed: {e}")


def extract_pdf_evidence(filepath: Union[str, Path]) -> SourceEvidence:
    import fitz

    filepath = Path(filepath)
    if filepath.suffix.lower() != ".pdf":
        raise ValueError("AI review currently supports text-extractable PDF sources only.")
    if filepath.stat().st_size > 40 * 1024 * 1024:
        raise ValueError("Source PDF exceeds the 40 MB limit.")
    content = filepath.read_bytes()
    if len(content) > 40 * 1024 * 1024:
        raise ValueError("Source PDF exceeds the 40 MB limit.")
    digest = hashlib.sha256(content).hexdigest()
    pages = []
    span_count = 0
    text_size = 0
    with fitz.open(stream=content, filetype="pdf") as document:
        if document.needs_pass:
            raise ValueError("Encrypted source PDFs are not supported.")
        if len(document) > 2000:
            raise ValueError("Source PDF exceeds the 2000-page limit.")
        for page_index, page in enumerate(document):
            spans = []
            for block_index, block in enumerate(page.get_text("dict", sort=False, flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]):
                if block.get("type") != 0:
                    continue
                for line_index, line in enumerate(block["lines"]):
                    for span_index, span in enumerate(line["spans"]):
                        if not span["text"].strip():
                            continue
                        span_count += 1
                        text_size += len(span["text"])
                        if span_count > 200000 or text_size > 8000000:
                            raise ValueError("Source PDF exceeds the evidence extraction limit.")
                        spans.append(SourceSpan(
                            span_id=f"{digest[:24]}:p{page_index}:b{block_index}:l{line_index}:s{span_index}",
                            page_index=page_index, block_index=block_index, line_index=line_index,
                            text=span["text"], bbox=tuple(span["bbox"]),
                            display_bbox=tuple(fitz.Rect(span["bbox"]) * page.rotation_matrix),
                        ))
            pages.append(SourcePage(
                page_index=page_index, page_number=page_index + 1, label=page.get_label() or str(page_index + 1),
                width=page.rect.width, height=page.rect.height, rotation=page.rotation,
                crop_box=tuple(page.cropbox), rotation_matrix=tuple(page.rotation_matrix), spans=spans,
                status="captured" if spans else "unverified", reason="" if spans else "no_extractable_text",
            ))
    return SourceEvidence(asset_id=digest, content_hash=digest, file_name=filepath.name, pages=pages)


# ---------------------------------------------------------------------------
# PDF Extraction via PyMuPDF
# ---------------------------------------------------------------------------

def _extract_pdf(filepath: Path) -> ExtractedSource:
    """Extract all content from PDF using PyMuPDF."""
    try:
        import fitz
    except ImportError:
        return ExtractedSource(
            file_path=filepath,
            error="PyMuPDF not installed; install with: pip install pymupdf",
        )

    try:
        doc = fitz.open(str(filepath))
    except Exception as e:
        return ExtractedSource(file_path=filepath, error=f"Failed to open PDF: {e}")

    all_content: List[ContentItem] = []
    page_texts: List[str] = []
    title = ""
    footnotes: List[str] = []

    for page_num in range(len(doc)):
        page = doc[page_num]
        text = page.get_text("text")
        page_texts.append(text)

        # Extract content items from this page
        items = _parse_content(text, page_num)
        all_content.extend(items)

        # Extract title and footnotes from first page
        if page_num == 0:
            lines = text.split("\n")
            for ln in lines[:20]:
                if re.match(r"^\s*(Table|Figure|Listing)\s+\d", ln, re.IGNORECASE):
                    title = re.sub(r"\s{2,}", " ", ln.strip())
                    break
            for ln in lines:
                if ln.strip() and re.match(
                    r"^(Source|Sources|Note|Notes|Abbreviations?|Program|Output|Data\s+(extract|cutoff)|Generated|Page\s+\d+)\b[:.]?",
                    ln.strip(),
                    re.IGNORECASE,
                ):
                    footnotes.append(re.sub(r"\s{2,}", " ", ln.strip()))

    doc.close()
    raw_text = "\n".join(page_texts)

    # Attempt grid reconstruction (monospace river detection)
    grids: List[List[List[str]]] = []
    try:
        from .grid_reconstructor import reconstruct_grid
        grid_result = reconstruct_grid(filepath)
        if grid_result.ok:
            grids = [grid_result.grid]
            # Use grid title/footnotes if we didn't find them from PyMuPDF
            if not title and grid_result.title:
                title = grid_result.title
            if not footnotes and grid_result.footnotes:
                footnotes = grid_result.footnotes
    except Exception:
        pass  # Grid reconstruction is best-effort; content extraction is primary

    if not all_content and not grids:
        return ExtractedSource(
            file_path=filepath,
            raw_text=raw_text,
            title=title,
            footnotes=footnotes,
            error="No extractable content found in PDF",
        )

    method = "pymupdf_content"
    if grids:
        method = "pymupdf_content+grid"

    return ExtractedSource(
        file_path=filepath,
        content=all_content,
        grids=grids,
        title=title,
        footnotes=footnotes,
        raw_text=raw_text,
        confidence=0.95,
        method=method,
    )


def _parse_content(text: str, page_num: int = 0) -> List[ContentItem]:
    """Parse all extractable numbers, percentages, and text from raw text.

    Returns list of ContentItem objects with type classification.
    """
    items: List[ContentItem] = []

    # Pattern for numbers (integers, decimals)
    number_pattern = r"\b(\d+(?:\.\d+)?)\b"

    # Pattern for percentages
    percentage_pattern = r"\b(\d+(?:\.\d+)?)\s*%"

    # Pattern for N= (sample sizes)
    n_pattern = r"N\s*=\s*(\d+)"

    lines = text.split("\n")
    for line in lines:
        line = line.strip()
        if not line:
            continue

        # Extract percentages first (to avoid double-counting)
        for match in re.finditer(percentage_pattern, line):
            value = match.group(1)
            items.append(
                ContentItem(
                    text=value,
                    item_type="percentage",
                    context=line[:100],
                    page=page_num,
                )
            )

        # Extract N= values
        for match in re.finditer(n_pattern, line):
            value = match.group(1)
            items.append(
                ContentItem(
                    text=value,
                    item_type="sample_size",
                    context=line[:100],
                    page=page_num,
                )
            )

        # Extract other numbers (that aren't already captured as percentages)
        for match in re.finditer(number_pattern, line):
            value = match.group(1)
            # Skip if this was already captured as percentage or N=
            is_percentage = re.search(rf"{re.escape(value)}\s*%", line)
            is_sample_size = re.search(rf"N\s*=\s*{re.escape(value)}", line)
            if not is_percentage and not is_sample_size:
                items.append(
                    ContentItem(
                        text=value,
                        item_type="number",
                        context=line[:100],
                        page=page_num,
                    )
                )

        # Extract notable text values (e.g., parameter names, adverse event names)
        # Look for capitalized phrases or quoted text
        text_pattern = r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\b"
        for match in re.finditer(text_pattern, line):
            phrase = match.group(1)
            # Filter out common noise
            if len(phrase) > 2 and phrase not in ["The", "And", "Or", "For", "With"]:
                items.append(
                    ContentItem(
                        text=phrase,
                        item_type="text",
                        context=line[:100],
                        page=page_num,
                    )
                )

    return items
