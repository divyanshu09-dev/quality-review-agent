"""Monospace PDF grid reconstruction via whitespace-river column detection.

Source TFLs are SAS PROC REPORT / R outputs rendered in Courier (monospace font).
Every character occupies a fixed-width cell, so columns are defined by vertical
"rivers" of whitespace running down the page.

Algorithm:
1. Extract words with x0/x1/top/bottom coordinates (pdfplumber).
2. Identify header zone (title, study info) vs. data zone.
3. Detect column boundaries by finding x-coordinate bands that are whitespace
   in ≥95% of data lines ("river detection").
4. Slice every data line at column boundaries → structured grid.
5. Merge wrapped continuation lines into their preceding logical row.
6. Output: List[List[str]] compatible with GridView.from_grid().
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple, Union

import pdfplumber


# ---------------------------------------------------------------------------
# Configuration (single location for all thresholds)
# ---------------------------------------------------------------------------

RIVER_WHITESPACE_RATIO = 0.90  # x-position must be empty in ≥90% of data lines
MIN_RIVER_WIDTH_PT = 3.0  # minimum whitespace gap to count as a river (points)
CHAR_WIDTH_PT = 4.2  # Courier character width (validated from source PDFs)
HEADER_SEPARATOR_RE = re.compile(r"^[\s_]+$")  # underline rows (_____)
FOOTNOTE_START_RE = re.compile(
    r"^\s*(Source|Sources|Note|Notes|Abbreviations?|"
    r"Program|Output|Data\s+(extract|cutoff)|Generated|Page\s+\d+|BLQ\s*=|"
    r"[A-Z]+=)\b",
    re.IGNORECASE,
)
TITLE_RE = re.compile(
    r"^\s*(Table|Figure|Listing)\s+\d", re.IGNORECASE
)
META_RE = re.compile(
    r"(Gilead Sciences|Study\s+GS-|Page\s+\d+\s+of\s+\d+)", re.IGNORECASE
)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class ReconstructedGrid:
    """A grid extracted from a source PDF."""
    grid: List[List[str]]  # rows × columns, first row = headers
    title: str = ""
    footnotes: List[str] = field(default_factory=list)
    page_range: Tuple[int, int] = (0, 0)  # start/end page indices
    confidence: float = 0.95
    column_boundaries: List[float] = field(default_factory=list)  # x-positions (debug)
    method: str = "monospace_river"

    @property
    def ok(self) -> bool:
        return len(self.grid) >= 2  # at least header + 1 data row


@dataclass
class _Word:
    """A word with its bounding box from pdfplumber."""
    text: str
    x0: float
    x1: float
    top: float
    bottom: float


@dataclass
class _Line:
    """A reconstructed text line (group of words at same vertical position)."""
    words: List[_Word]
    top: float
    bottom: float
    text: str = ""  # full line text (set after assembly)

    @property
    def x_min(self) -> float:
        return self.words[0].x0 if self.words else 0

    @property
    def x_max(self) -> float:
        return self.words[-1].x1 if self.words else 0


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def reconstruct_grid(filepath: Union[str, Path]) -> ReconstructedGrid:
    """Reconstruct a structured grid from a monospace source TFL PDF.

    Returns a ReconstructedGrid with grid[0] = header row, grid[1:] = data rows.
    Falls back gracefully if reconstruction fails.
    """
    filepath = Path(filepath)
    try:
        pdf = pdfplumber.open(str(filepath))
    except Exception as e:
        return ReconstructedGrid(grid=[], title="", confidence=0.0,
                                 method=f"error: {e}")

    try:
        title = ""
        footnotes: List[str] = []
        all_data_lines: List[_Line] = []
        header_row_line: Optional[_Line] = None

        for page_idx in range(len(pdf.pages)):
            page = pdf.pages[page_idx]
            page_lines = _extract_lines(page)

            if not page_lines:
                continue

            # Extract title from first occurrence
            if not title:
                for line in page_lines:
                    if TITLE_RE.match(line.text.strip()):
                        title = re.sub(r"\s{2,}", " ", line.text.strip())
                        break

            # Classify zones for THIS page
            data_lines, page_header, footnote_lines = _classify_lines(page_lines)

            # Take header from first page only
            if page_idx == 0 and page_header:
                header_row_line = page_header

            # Collect data lines from all pages
            all_data_lines.extend(data_lines)

            # Collect footnotes from last page only (or first occurrence)
            if page_idx == len(pdf.pages) - 1:
                for ln in footnote_lines:
                    footnotes.append(re.sub(r"\s{2,}", " ", ln.text.strip()))

        if not all_data_lines:
            return ReconstructedGrid(grid=[], title=title, footnotes=footnotes,
                                     confidence=0.0)

        # Detect column boundaries from data lines
        col_boundaries = _detect_columns(all_data_lines, header_row_line)

        if not col_boundaries:
            return ReconstructedGrid(grid=[], title=title, footnotes=footnotes,
                                     confidence=0.3,
                                     method="monospace_river_failed")

        # Slice lines into grid cells
        raw_rows = _slice_to_grid(all_data_lines, col_boundaries)

        # Build header row from the header line
        if header_row_line:
            header_cells = _slice_line(header_row_line, col_boundaries)
        else:
            # Fallback: use first data line as header
            header_cells = raw_rows.pop(0) if raw_rows else []

        # Merge wrapped continuation lines
        merged_rows = _merge_wrapped_lines(raw_rows, len(col_boundaries) + 1)

        # Drop empty columns (>90% of rows have empty cells in that column)
        grid: List[List[str]] = [header_cells] + merged_rows
        grid = _drop_empty_columns(grid)

        return ReconstructedGrid(
            grid=grid,
            title=title,
            footnotes=footnotes,
            page_range=(0, len(pdf.pages) - 1),
            confidence=0.95,
            column_boundaries=col_boundaries,
        )
    finally:
        pdf.close()


# ---------------------------------------------------------------------------
# Word extraction and line grouping
# ---------------------------------------------------------------------------

def _extract_lines(page) -> List[_Line]:
    """Extract words from page and group into horizontal lines."""
    words_raw = page.extract_words(
        x_tolerance=1,  # tight: don't merge across column gaps
        y_tolerance=2,  # allow slight vertical jitter
        keep_blank_chars=False,
    )

    if not words_raw:
        return []

    # Build _Word objects
    words = [
        _Word(
            text=w["text"],
            x0=w["x0"],
            x1=w["x1"],
            top=w["top"],
            bottom=w["bottom"],
        )
        for w in words_raw
    ]

    # Group words into lines by vertical position (cluster by top coordinate)
    words.sort(key=lambda w: (w.top, w.x0))
    lines: List[_Line] = []
    current_line_words: List[_Word] = []
    current_top: float = -999

    for w in words:
        if abs(w.top - current_top) > 3.0:  # new line threshold (3pt vertical gap)
            if current_line_words:
                lines.append(_build_line(current_line_words))
            current_line_words = [w]
            current_top = w.top
        else:
            current_line_words.append(w)

    if current_line_words:
        lines.append(_build_line(current_line_words))

    return lines


def _build_line(words: List[_Word]) -> _Line:
    """Build a _Line from a group of words, reconstructing full text with spacing."""
    words.sort(key=lambda w: w.x0)
    # Reconstruct text preserving approximate spacing
    parts = []
    for i, w in enumerate(words):
        if i > 0:
            gap = w.x0 - words[i - 1].x1
            if gap > CHAR_WIDTH_PT * 1.5:
                # Multi-char gap: insert spaces proportional to gap size
                n_spaces = max(1, int(gap / CHAR_WIDTH_PT))
                parts.append(" " * n_spaces)
            elif gap > 0.5:
                parts.append(" ")
        parts.append(w.text)

    line = _Line(
        words=words,
        top=min(w.top for w in words),
        bottom=max(w.bottom for w in words),
        text="".join(parts),
    )
    return line


# ---------------------------------------------------------------------------
# Line classification
# ---------------------------------------------------------------------------

def _classify_lines(
    all_lines: List[_Line],
) -> Tuple[List[_Line], Optional[_Line], List[_Line]]:
    """Classify lines into: data lines, header row, footnotes.

    Strategy:
    - Lines matching META_RE or TITLE_RE → skip (header zone)
    - Lines matching HEADER_SEPARATOR_RE (all underscores) → separator
    - The line just BEFORE the first data block (after last separator in header zone)
      is the column header row
    - Lines after the last separator at the bottom → footnotes
    - Everything else → data lines
    """
    # Find separator positions (_____ lines)
    sep_indices = []
    for i, line in enumerate(all_lines):
        if HEADER_SEPARATOR_RE.match(line.text):
            sep_indices.append(i)

    if not sep_indices:
        # No separators found — treat all non-meta lines as data
        data_lines = [
            ln for ln in all_lines
            if not META_RE.search(ln.text) and not TITLE_RE.match(ln.text.strip())
        ]
        return data_lines, None, []

    # Identify zones based on separators
    # Pattern: header separators are usually in groups of 2-3 at the top
    # followed by the column header line, then another separator, then data.
    # Footer separator is a single long line near the bottom.

    # Find the last separator in the "header block" (consecutive separators near top)
    header_end_sep = sep_indices[0]
    for i in range(1, len(sep_indices)):
        # If separators are close together (within 5 lines), they're part of header block
        if sep_indices[i] - sep_indices[i - 1] <= 5:
            header_end_sep = sep_indices[i]
        else:
            break

    # Find footer separator (if present — usually a long _____ line near bottom)
    footer_start = len(all_lines)
    if len(sep_indices) > 1:
        last_sep = sep_indices[-1]
        # If the last separator is well after the header block, it's the footer
        if last_sep > header_end_sep + 3:
            footer_start = last_sep

    # Column header: collect ALL non-separator, non-meta lines between
    # the first separator and the last header separator. These form the
    # multi-line column header (e.g., "VES + VRC + CAP" on line 1, "(N=20)" on line 2).
    header_row_line = None
    header_zone_lines: List[_Line] = []
    first_sep = sep_indices[0]
    for i in range(first_sep + 1, header_end_sep):
        ln = all_lines[i]
        if HEADER_SEPARATOR_RE.match(ln.text):
            continue
        if not ln.text.strip():
            continue
        if META_RE.search(ln.text) or TITLE_RE.match(ln.text.strip()):
            continue
        header_zone_lines.append(ln)

    if header_zone_lines:
        # Merge multiple header lines into one composite _Line
        # by combining all their words (preserves x-positions for slicing)
        all_header_words = []
        for hl in header_zone_lines:
            all_header_words.extend(hl.words)
        if all_header_words:
            header_row_line = _Line(
                words=all_header_words,
                top=min(word.top for word in all_header_words),
                bottom=max(word.bottom for word in all_header_words),
                text=" ".join(line.text for line in header_zone_lines),
            )

    # Data lines: between header_end_sep+1 and footer_start
    data_lines = []
    for i in range(header_end_sep + 1, footer_start):
        ln = all_lines[i]
        if HEADER_SEPARATOR_RE.match(ln.text):
            continue  # skip any mid-table separators
        if not ln.text.strip():
            continue
        data_lines.append(ln)

    # Footnote lines: everything after footer separator
    footnote_lines = []
    for i in range(footer_start + 1, len(all_lines)):
        ln = all_lines[i]
        if ln.text.strip() and not HEADER_SEPARATOR_RE.match(ln.text):
            footnote_lines.append(ln)

    return data_lines, header_row_line, footnote_lines


# ---------------------------------------------------------------------------
# Column boundary detection (whitespace river detection)
# ---------------------------------------------------------------------------

def _detect_columns(
    data_lines: List[_Line],
    header_line: Optional[_Line],
) -> List[float]:
    """Detect column boundaries using x-coordinate gap analysis.

    For monospace text, columns are separated by consistent whitespace gaps.
    We find gaps by looking for x-coordinate ranges that have no words across
    most data lines.

    Returns a list of x-coordinate split points (column boundary positions).
    """
    if not data_lines:
        return []

    # Determine the extent of the table
    all_words = []
    for ln in data_lines:
        all_words.extend(ln.words)
    if header_line:
        all_words.extend(header_line.words)

    if not all_words:
        return []

    x_min = min(w.x0 for w in all_words)
    x_max = max(w.x1 for w in all_words)

    # Quantize x-axis into bins (each bin = half a character width)
    bin_width = CHAR_WIDTH_PT / 2
    n_bins = int((x_max - x_min) / bin_width) + 1
    n_lines = len(data_lines)

    if n_bins < 2 or n_lines < 2:
        return []

    # Count how many lines have a word covering each bin
    occupancy = [0] * n_bins

    for ln in data_lines:
        for w in ln.words:
            start_bin = int((w.x0 - x_min) / bin_width)
            end_bin = int((w.x1 - x_min) / bin_width)
            for b in range(max(0, start_bin), min(n_bins, end_bin + 1)):
                occupancy[b] += 1

    # Find river regions: consecutive bins with occupancy < (1 - RIVER_WHITESPACE_RATIO) * n_lines
    threshold = (1 - RIVER_WHITESPACE_RATIO) * n_lines
    rivers: List[Tuple[float, float]] = []  # (start_x, end_x) of each river
    in_river = False
    river_start = 0.0

    for b in range(n_bins):
        is_empty = occupancy[b] <= threshold
        if is_empty and not in_river:
            in_river = True
            river_start = x_min + b * bin_width
        elif not is_empty and in_river:
            in_river = False
            river_end = x_min + b * bin_width
            river_width = river_end - river_start
            if river_width >= MIN_RIVER_WIDTH_PT:
                rivers.append((river_start, river_end))

    if in_river:
        river_end = x_min + n_bins * bin_width
        if river_end - river_start >= MIN_RIVER_WIDTH_PT:
            rivers.append((river_start, river_end))

    # Column boundaries are the midpoints of each river
    boundaries = [(r[0] + r[1]) / 2 for r in rivers]

    # Refine: if header_line provided, validate boundaries against header words
    if header_line and boundaries:
        boundaries = _refine_with_header(boundaries, header_line)

    return boundaries


def _refine_with_header(
    boundaries: List[float],
    header_line: _Line,
) -> List[float]:
    """Refine column boundaries using header word positions.

    If a boundary falls within a header word, adjust it to not split that word.
    """
    refined = []
    for bx in boundaries:
        splits_word = False
        for w in header_line.words:
            if w.x0 < bx < w.x1:
                splits_word = True
                break
        if not splits_word:
            refined.append(bx)
    return refined


# ---------------------------------------------------------------------------
# Grid slicing
# ---------------------------------------------------------------------------

def _slice_to_grid(
    data_lines: List[_Line],
    col_boundaries: List[float],
) -> List[List[str]]:
    """Slice each data line into cells at column boundaries."""
    rows: List[List[str]] = []
    for ln in data_lines:
        cells = _slice_line(ln, col_boundaries)
        rows.append(cells)
    return rows


def _slice_line(line: _Line, col_boundaries: List[float]) -> List[str]:
    """Slice a single line into cells at the given x-coordinate boundaries.

    Each word is assigned to the column whose boundaries contain its center x.
    """
    n_cols = len(col_boundaries) + 1
    cells: List[List[str]] = [[] for _ in range(n_cols)]

    for w in line.words:
        center_x = (w.x0 + w.x1) / 2
        col_idx = 0
        for i, bx in enumerate(col_boundaries):
            if center_x > bx:
                col_idx = i + 1
            else:
                break
        if col_idx < n_cols:
            cells[col_idx].append(w.text)

    # Join words within each cell with spaces
    return [" ".join(parts).strip() for parts in cells]


# ---------------------------------------------------------------------------
# Empty column removal
# ---------------------------------------------------------------------------

def _drop_empty_columns(grid: List[List[str]]) -> List[List[str]]:
    """Remove columns that are empty in >90% of data rows."""
    if not grid or len(grid) < 2:
        return grid

    n_cols = max(len(row) for row in grid)
    n_data_rows = len(grid) - 1  # exclude header

    if n_data_rows < 1:
        return grid

    # Count non-empty cells per column (skip header row)
    col_fill = [0] * n_cols
    for row in grid[1:]:
        for col_i, cell in enumerate(row):
            if cell.strip():
                col_fill[col_i] += 1

    # Keep columns with >10% fill rate
    keep_cols = [i for i in range(n_cols) if col_fill[i] > n_data_rows * 0.10]

    if len(keep_cols) == n_cols:
        return grid  # nothing to drop

    # Filter grid to keep only non-empty columns
    return [
        [row[i] if i < len(row) else "" for i in keep_cols]
        for row in grid
    ]


# ---------------------------------------------------------------------------
# Wrapped line merging
# ---------------------------------------------------------------------------

def _merge_wrapped_lines(
    rows: List[List[str]],
    n_cols: int,
) -> List[List[str]]:
    """Merge genuine wrapped continuation lines into their preceding logical row.

    A line is only treated as a continuation (wrapped label) when:
    - Only the first cell (label column) has content
    - All data columns (1+) are empty
    - The PRECEDING row also has no data values (indicating a multi-line
      category/header that spans multiple physical lines)

    This conservative approach avoids merging category headers (like "Sex at Birth")
    into the preceding data row (like "Min, Max  23, 32").  Category-only rows
    pass through as-is and are handled downstream by GridView.from_grid().
    """
    if not rows:
        return []

    merged: List[List[str]] = []

    for row in rows:
        has_data = any(cell.strip() for cell in row[1:]) if len(row) > 1 else False
        has_label = bool(row[0].strip()) if row else False

        if not has_data and has_label and merged:
            # Only merge if preceding row ALSO had no data values
            # (multi-line category/header spanning multiple lines)
            prev_has_data = any(
                cell.strip() for cell in merged[-1][1:]
            ) if len(merged[-1]) > 1 else False

            if not prev_has_data:
                # Both are label-only → likely a multi-line header, merge
                prev_label = merged[-1][0]
                continuation = row[0].strip()
                if prev_label:
                    merged[-1][0] = prev_label + " " + continuation
                else:
                    merged[-1][0] = continuation
            else:
                # Previous row has data → this is a NEW row (category header)
                merged.append(row)
        else:
            merged.append(row)

    return merged


# ---------------------------------------------------------------------------
# Debug utilities
# ---------------------------------------------------------------------------

def debug_grid(filepath: Union[str, Path]) -> dict:
    """Run grid reconstruction with full debug output.

    Returns a dict with column boundaries, raw lines, classified zones,
    and the final grid — useful for visual inspection and debugging.
    """
    filepath = Path(filepath)
    pdf = pdfplumber.open(str(filepath))

    all_lines: List[_Line] = []
    for page in pdf.pages:
        all_lines.extend(_extract_lines(page))
    pdf.close()

    data_lines, header_line, footnote_lines = _classify_lines(all_lines)
    col_boundaries = _detect_columns(data_lines, header_line)

    result = reconstruct_grid(filepath)

    return {
        "file": filepath.name,
        "total_lines": len(all_lines),
        "data_lines": len(data_lines),
        "header_text": header_line.text if header_line else None,
        "footnotes": [ln.text.strip() for ln in footnote_lines],
        "column_boundaries_x": [round(b, 1) for b in col_boundaries],
        "n_columns": len(col_boundaries) + 1,
        "grid_rows": len(result.grid),
        "grid_preview": result.grid[:10] if result.grid else [],
        "confidence": result.confidence,
    }
