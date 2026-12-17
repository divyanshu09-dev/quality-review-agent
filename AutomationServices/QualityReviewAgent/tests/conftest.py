"""Shared fixtures: synthetic, non-proprietary CSR/TFL sample files."""

import sys
from pathlib import Path

import pytest
from typing import List

# Make backend modules importable when pytest runs from anywhere.
BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


SOURCE_PDF_TEXT = """\
                                 Table 15.8.3.1
                    Demographics - Safety Analysis Set
________________________________________________________________________

                                                  Drug A
                                                  (N=20)
________________________________________________________________________
Age (years)
  n                                               20
  Mean (SD)                                       27.0 (2.4)
Sex, n (%)
  Female                                          12 (60.0%)
  Male                                            8 (40.0%)
________________________________________________________________________
Source: ADSL
Note: Percentages are based on the number of participants in the set.
"""


@pytest.fixture
def source_pdf(tmp_path: Path) -> Path:
    """A line-less, monospace TFL-style source PDF (the common SAS layout)."""
    import fitz

    pdf_path = tmp_path / "sources" / "Table 15.8.3.1.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)

    doc = fitz.open()
    page = doc.new_page()
    y = 60
    for line in SOURCE_PDF_TEXT.split("\n"):
        page.insert_text((40, y), line, fontname="cour", fontsize=8)
        y += 11
    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


def make_csr_docx(
    path: Path,
    table_values: List[List[str]],
    caption: str = "Table 14.1.2: Demographics",
    source_line: str = "Source: Table 15.8.3.1",
) -> Path:
    """Build a minimal CSR DOCX: caption, table, source line."""
    from docx import Document

    doc = Document()
    doc.add_paragraph("4.1 Demographics", style="Heading 1")
    doc.add_paragraph(
        "Demographic characteristics are summarized in Table 14.1.2."
    )
    doc.add_paragraph(caption)

    table = doc.add_table(rows=len(table_values), cols=len(table_values[0]))
    for i, row in enumerate(table_values):
        for j, val in enumerate(row):
            table.cell(i, j).text = val

    if source_line:
        doc.add_paragraph(source_line)
    doc.add_paragraph("Further text follows the table.")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


# Target table matching the source PDF above, with deliberate errors:
#   - Mean (SD): 27.5 vs 27.0          -> numeric_mismatch
#   - Female: 60% vs 60.0%             -> precision_mismatch
#   - Male row: 9 vs 8                 -> numeric_mismatch
TARGET_WITH_ERRORS = [
    ["", "Drug A\n(N=20)"],
    ["Age (years)", ""],
    ["n", "20"],
    ["Mean (SD)", "27.5 (2.4)"],
    ["Sex, n (%)", ""],
    ["Female", "12 (60%)"],
    ["Male", "9 (40.0%)"],
]

TARGET_CLEAN = [
    ["", "Drug A\n(N=20)"],
    ["Age (years)", ""],
    ["n", "20"],
    ["Mean (SD)", "27.0 (2.4)"],
    ["Sex, n (%)", ""],
    ["Female", "12 (60.0%)"],
    ["Male", "8 (40.0%)"],
]
