"""Comparator module — layered document comparison engine."""
from .engine import run_comparison
from .numeric_match import compare_numeric
from .metadata_match import compare_metadata
from .table_structure_match import compare_structure
from .table_coverage_match import compare_coverage
from .document_reference_match import check_document_references
