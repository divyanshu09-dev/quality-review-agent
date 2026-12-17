"""RuleViolation — shared result type returned by all rule functions."""

from dataclasses import dataclass
from typing import Optional


@dataclass
class RuleViolation:
    """A single violation detected by a document-level rule.

    Attributes:
        rule_id:     Rule identifier, e.g. "TF-001".
        category:    Broad category, e.g. "Tables and Figures".
        severity:    "high" | "medium" | "low".
        message:     Human-readable description shown to the reviewer.
        entity:      The specific item involved (table ID, abbreviation term, etc.).
        location:    Section heading or context string where the issue was found.
        page_number: Page number of the issue, if known (1-indexed).
    """
    rule_id: str
    category: str
    severity: str
    message: str
    entity: str = ""
    location: str = ""
    page_number: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "category": self.category,
            "severity": self.severity,
            "message": self.message,
            "entity": self.entity,
            "location": self.location,
            "page_number": self.page_number,
        }
