"""Parser module — document extraction and normalization."""
from .schema import (
    Abbreviation,
    NormalizedDocument,
    NormalizedFigure,
    NormalizedTable,
    TextReference,
)
from .pdf_parser import parse_pdf
from .docx_parser import parse_docx, parse_docx_document
from .rtf_parser import parse_rtf
