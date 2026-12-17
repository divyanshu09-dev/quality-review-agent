"""Rule registry — decorator and pipeline runner.

Usage
-----
Register a rule::

    from rules.registry import rule

    @rule("TF-001", "Tables and Figures", severity="high")
    def check_reference_coverage(doc: NormalizedDocument) -> List[RuleViolation]:
        ...

Run all registered rules against a document::

    from rules.registry import run_rules
    violations = run_rules(normalized_document)
"""

from typing import Callable, List

from ..parser.schema import NormalizedDocument
from .violation import RuleViolation

# Global ordered list of registered rules.
# Populated at import time by the @rule decorator.
RULES: List[dict] = []


def rule(rule_id: str, category: str, severity: str = "high"):
    """Decorator that registers a function as a named rule.

    Args:
        rule_id:  Unique identifier, e.g. "TF-001".
        category: Display category, e.g. "Tables and Figures".
        severity: Default severity if the rule function does not override it.
    """
    def decorator(fn: Callable[[NormalizedDocument], List[RuleViolation]]):
        RULES.append({
            "id": rule_id,
            "category": category,
            "severity": severity,
            "fn": fn,
        })
        return fn
    return decorator


def run_rules(document: NormalizedDocument) -> List[RuleViolation]:
    """Run every registered rule against a document and return all violations."""
    results: List[RuleViolation] = []
    for r in RULES:
        results.extend(r["fn"](document))
    return results
