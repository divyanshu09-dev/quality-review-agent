"""Rules package — document-level quality checks.

Importing this package registers all rules via the @rule decorator.
Use run_rules(document) to execute the full pipeline.

    from rules import run_rules
    violations = run_rules(normalized_document)
"""
from .registry import RULES, run_rules
from .violation import RuleViolation

# Import rule modules to trigger decorator registration
from . import tables_figures  # noqa: F401  — TF-001, TF-003
from . import text_stats      # noqa: F401  — TS-004, TS-005
from . import data_quality    # noqa: F401  — DQ-001 through DQ-007

__all__ = ["RULES", "run_rules", "RuleViolation"]
