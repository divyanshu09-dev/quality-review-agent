"""Comparison engine — orchestrates all comparison layers.

Each layer is a standalone module that accepts (target, source) and returns
a list of Discrepancy objects. The engine runs all layers and merges results.
"""

from typing import List

from ..parser.schema import NormalizedTable
from .discrepancy import Discrepancy
from .numeric_match import compare_numeric
from .metadata_match import compare_metadata
from .table_structure_match import compare_structure
from .table_coverage_match import compare_coverage


def run_comparison(
    target: NormalizedTable,
    source: NormalizedTable,
) -> List[Discrepancy]:
    """Run all comparison layers and return merged discrepancies.

    Layers (executed in order):
    1. Metadata — title, study ID, sample size, treatment arm consistency
    2. Table structure — titles, row/column headings, footnotes, abbreviations
    3. Numeric — cell-by-cell value comparison using label-aligned matching
    4. Coverage/alerts — full-row/full-column issues and significance alerts

    Args:
        target: The CSR/target table being reviewed.
        source: The source/reference table (ground truth).

    Returns:
        Combined list of Discrepancy objects from all layers.
    """
    results: List[Discrepancy] = []

    results.extend(compare_metadata(target, source))
    results.extend(compare_structure(target, source))
    results.extend(compare_numeric(target, source))
    results.extend(compare_coverage(target, source))

    return results
