"""Shared Discrepancy dataclass used by all comparison layers."""

from dataclasses import dataclass
from typing import Optional


@dataclass
class Discrepancy:
    """A single detected mismatch between target and source tables."""
    row: int
    col: int
    target_value: Optional[str] = None
    source_value: Optional[str] = None
    discrepancy_type: str = "numeric_mismatch"
    severity: str = "high"
    message: str = ""
    source_file: str = ""
    rule_id: str = ""

    def to_dict(self) -> dict:
        return {
            "row": self.row,
            "col": self.col,
            "target_value": self.target_value,
            "source_value": self.source_value,
            "type": self.discrepancy_type,
            "severity": self.severity,
            "message": self.message,
            "source_file": self.source_file,
            "rule_id": self.rule_id,
        }
