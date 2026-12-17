"""PDF table extraction using pdfplumber text extraction (layout mode).

These PDFs are text-formatted tables (no borders/lines) from SAS output.
We use layout=True to preserve column alignment, then split by whitespace gaps.
"""

import re
from pathlib import Path
from typing import List, Tuple, Union

import pandas as pd
import pdfplumber

from .schema import NormalizedTable


def parse_pdf(filepath: Union[str, Path]) -> List[NormalizedTable]:
    """Parse a PDF file and extract tables from text layout.

    Args:
        filepath: Path to the PDF file.

    Returns:
        List of NormalizedTable objects (one per table/page group).
    """
    filepath = Path(filepath)
    pdf = pdfplumber.open(str(filepath))

    all_text_lines: List[str] = []
    for page in pdf.pages:
        text = page.extract_text(layout=True)
        if text:
            all_text_lines.extend(text.split("\n"))
    pdf.close()

    if not all_text_lines:
        return []

    # Parse the text into structured data
    title = _extract_title(all_text_lines)
    column_header = _extract_column_header(all_text_lines)
    footnotes = _extract_footnotes(all_text_lines)
    rows = _extract_data_rows(all_text_lines)

    if not rows:
        return []

    # Build DataFrame with two columns: label and value
    df = pd.DataFrame(rows, columns=["", column_header or "Value"])

    # Keep rows with empty values (category headers) — the comparator needs them
    # Only drop rows where BOTH columns are empty
    df = df.dropna(how="all").reset_index(drop=True)

    normalized = NormalizedTable(
        title=title,
        source_id=filepath.name,
        column_headers=list(df.columns),
        data=df,
        footnotes=footnotes,
        page_number=1,
    )

    return [normalized]


def _extract_title(lines: List[str]) -> str:
    """Extract the table title (e.g. 'Table 15.8.3.1: Demographics...')."""
    for line in lines[:15]:
        line = line.strip()
        if re.match(r"^Table\s+\d", line, re.IGNORECASE):
            return line
    return ""


def _extract_column_header(lines: List[str]) -> str:
    """Extract the column header line (treatment arm + N).

    Looks for patterns like 'VES + VRC + CAP' followed by '(N=20)'.
    """
    for i, line in enumerate(lines):
        n_match = re.match(r"^\s*\(N\s*=\s*(\d+)\)\s*$", line.strip())
        if n_match:
            for j in range(i - 1, max(i - 3, -1), -1):
                prev = lines[j].strip()
                if prev and not prev.startswith("_"):
                    return f"{prev}\n{line.strip()}"
            return line.strip()
    return "Value"


def _extract_footnotes(lines: List[str]) -> List[str]:
    """Extract footnotes from the end of the document."""
    footnotes = []
    footnote_patterns = [
        r"^Denominator",
        r"^Age\s+\(in",
        r"^Not Permitted",
        r"^Body Mass",
        r"^Data Extracted",
        r"^Source:",
        r"^Note:",
        r"^Abbreviation",
        r"^[A-Z]+ =",
    ]
    combined = "|".join(f"({p})" for p in footnote_patterns)

    for line in lines:
        line = line.strip()
        if line and re.match(combined, line):
            footnotes.append(line)

    return footnotes


def _extract_data_rows(lines: List[str]) -> List[Tuple[str, str]]:
    """Parse text lines into (label, value) pairs.

    Strategy:
    - Skip header/title lines and separator lines (underscores)
    - For data lines: split on the large whitespace gap between label and value
    - Keep category headers (rows with label but no value)
    """
    rows: List[Tuple[str, str]] = []

    # Find the start of data (after the 2nd separator line)
    data_start = 0
    separator_count = 0
    for i, line in enumerate(lines):
        if re.match(r"^\s*_{5,}", line):
            separator_count += 1
            if separator_count == 2:
                data_start = i + 1
                break

    # Find the end of data (next separator or footnotes)
    data_end = len(lines)
    for i in range(data_start, len(lines)):
        line = lines[i].strip()
        if re.match(r"^_{5,}", line):
            data_end = i
            break

    # Footnote patterns to skip (generic TFL footer conventions)
    footnote_patterns = [
        r"^Denominator", r"^Data Extract", r"^Source:",
        r"^Note:", r"^Abbreviation", r"^[A-Z]+ =",
        r"^Page\s+\d", r"^Program", r"^Generated",
    ]
    footnote_combined = "|".join(f"({p})" for p in footnote_patterns)

    # Page header patterns to skip on continuation pages (generic)
    skip_patterns = [
        r"^Table\s+\d",
        r"^Figure\s+\d",
        r"^Listing\s+\d",
        r"^\(N\s*=",
        r"^(Study|Protocol)\b",
    ]
    skip_combined = "|".join(f"({p})" for p in skip_patterns)

    for i in range(data_start, data_end):
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            continue
        if re.match(r"^\s*_{3,}", line):
            continue
        if re.match(footnote_combined, stripped):
            continue
        if re.match(skip_combined, stripped):
            continue

        # Parse the line: split on 3+ spaces (layout mode preserves alignment)
        label, value = _split_label_value(line)
        if label:
            rows.append((label, value))

    return rows


def _split_label_value(line: str) -> Tuple[str, str]:
    """Split a layout-preserved text line into label and value.

    In layout mode, columns are separated by multiple spaces.
    Examples (with leading spaces stripped):
        '  N                                 20'        -> ('N', '20')
        '  Mean (SD)                         27 (2.4)' -> ('Mean (SD)', '27 (2.4)')
        '  Female                             20 (100.0%)' -> ('Female', '20 (100.0%)')
        'Age (years)                                   '   -> ('Age (years)', '')
    """
    stripped = line.strip()
    if not stripped:
        return ("", "")

    # Split on 3+ consecutive spaces
    parts = re.split(r'\s{3,}', stripped)

    if len(parts) >= 2:
        label = parts[0].strip()
        # Find last non-empty part as the value
        value = ""
        for p in parts[1:]:
            p = p.strip()
            if p:
                value = p
        return (label, value)

    # No large gap — this is a category header with no value
    return (stripped, "")
