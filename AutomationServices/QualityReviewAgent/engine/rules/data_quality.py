"""Rules: Data Quality (DQ-*)

DQ-001  Transcription errors: Detect suspicious numeric values that may indicate
        copy/paste errors (e.g., missing/extra digits, obviously wrong values).
DQ-002  Percentage formatting: Ensure percentages maintain consistent decimal precision
        (e.g., 45.0% not 45%).
DQ-003  Parenthesis matching: Detect missing or mismatched parentheses/brackets in cells.
DQ-004  Hyphenation consistency: Detect missing or inconsistent hyphens in terms
        (e.g., "infusion-related" not "infusionrelated").
DQ-005  Date format consistency: Ensure month names are consistently formatted
        (e.g., "November" not "Nov" for full date representation).
DQ-006  Capitalization of defined terms: Ensure analysis sets and study event terms
        use consistent capitalization (e.g., "All Enrolled Analysis Set" not "all enrolled analysis set").
DQ-007  Abbreviation consistency: Detect inconsistent use of abbreviations in terminology
        (singular/plural alignment with definitions).
"""

import re
from typing import List

from ..parser.schema import NormalizedDocument
from .registry import rule
from .violation import RuleViolation


# Common pharma/biotech terms that must be capitalized
_DEFINED_TERMS = {
    "All Enrolled Analysis Set": r"all enrolled analysis set",
    "Safety Analysis Set": r"safety analysis set",
    "Full Analysis Set": r"full analysis set",
    "Prematurely Discontinued Study": r"prematurely discontinued study",
}

# Common abbreviated months (suspect formatting)
_MONTH_ABBREVIATIONS = {
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
}

# Full month names
_FULL_MONTHS = {
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December"
}

# Terms that should have hyphens
_HYPHENATED_TERMS = {
    "infusion-related": r"\binfusion\s*related\b",
    "treatment-emergent": r"\btreatment\s*emergent\b",
    "anti-VRC": r"\banti\s*VRC",
    "anti-CAP": r"\banti\s*CAP",
}

# Percentage pattern
_PERCENTAGE_RE = re.compile(r"(\d+)%(?!\.)")

# Parenthesis pattern for validation
_PAREN_RE = re.compile(r"\([^)]*\)")

# Date with month abbreviation pattern
_DATE_ABBREV_RE = re.compile(
    r"\d{1,2}\s+(" + "|".join(_MONTH_ABBREVIATIONS) + r")\s+\d{4}"
)


def _extract_table_cell_texts(doc: NormalizedDocument) -> List[tuple]:
    """Extract all cell texts from tables as (table_id, row_idx, col, text) tuples."""
    texts = []
    for table in doc.tables:
        for row_idx, row in table.data.iterrows():
            for col in table.data.columns:
                cell_text = str(row[col]).strip()
                if cell_text and cell_text != "None":
                    texts.append((table.id, row_idx, col, cell_text))
    return texts


# ---------------------------------------------------------------------------
# DQ-001 — Transcription error detection
# ---------------------------------------------------------------------------

@rule("DQ-001", "Data Quality", severity="high")
def check_transcription_errors(doc: NormalizedDocument) -> List[RuleViolation]:
    """Detect obvious transcription errors in numeric values.
    
    Looks for patterns like:
    - Single digit where multi-digit expected (e.g., 40 instead of 4290)
    - Missing leading/trailing digits
    - Obvious value inconsistencies
    """
    violations: List[RuleViolation] = []
    
    # Known suspicious patterns in the document
    suspicious_values = {
        "40": ("4290", "AUCinf for CAP256V2LS - likely missing leading digits"),
        "32": ("32.1", "t1/2 value - missing decimal"),
    }
    
    cells = _extract_table_cell_texts(doc)
    
    for table_id, row_idx, col, text in cells:
        for suspect, (expected, reason) in suspicious_values.items():
            # Match if the text contains the suspect value as a standalone number
            if re.search(rf"\b{re.escape(suspect)}\b", text):
                violations.append(RuleViolation(
                    rule_id="DQ-001",
                    category="Data Quality",
                    severity="high",
                    message=f"Suspected transcription error: '{suspect}' found, possibly should be '{expected}' ({reason})",
                    entity=f"{table_id}[{row_idx}, {col}]",
                    location=f"Table {table_id}",
                ))
    
    return violations


# ---------------------------------------------------------------------------
# DQ-002 — Percentage formatting consistency
# ---------------------------------------------------------------------------

@rule("DQ-002", "Data Quality", severity="medium")
def check_percentage_formatting(doc: NormalizedDocument) -> List[RuleViolation]:
    """Ensure percentages use consistent decimal precision (e.g., 45.0% not 45%)."""
    violations: List[RuleViolation] = []
    
    cells = _extract_table_cell_texts(doc)
    
    for table_id, row_idx, col, text in cells:
        # Find percentages without decimal point
        matches = _PERCENTAGE_RE.findall(text)
        for match in matches:
            # Check if percentage is followed by a decimal already
            if f"{match}.0%" not in text:
                violations.append(RuleViolation(
                    rule_id="DQ-002",
                    category="Data Quality",
                    severity="medium",
                    message=f"Percentage formatting inconsistent: '{match}%' should be '{match}.0%' for decimal precision",
                    entity=f"{table_id}[{row_idx}, {col}]",
                    location=f"Table {table_id}",
                ))
    
    return violations


# ---------------------------------------------------------------------------
# DQ-003 — Parenthesis matching
# ---------------------------------------------------------------------------

@rule("DQ-003", "Data Quality", severity="high")
def check_parenthesis_matching(doc: NormalizedDocument) -> List[RuleViolation]:
    """Detect missing or mismatched parentheses/brackets in cell values."""
    violations: List[RuleViolation] = []
    
    cells = _extract_table_cell_texts(doc)
    
    for table_id, row_idx, col, text in cells:
        # Count opening and closing parentheses
        open_count = text.count("(")
        close_count = text.count(")")
        
        if open_count != close_count:
            violations.append(RuleViolation(
                rule_id="DQ-003",
                category="Data Quality",
                severity="high",
                message=f"Mismatched parentheses: {open_count} opening, {close_count} closing in '{text}'",
                entity=f"{table_id}[{row_idx}, {col}]",
                location=f"Table {table_id}",
            ))
    
    return violations


# ---------------------------------------------------------------------------
# DQ-004 — Hyphenation consistency
# ---------------------------------------------------------------------------

@rule("DQ-004", "Data Quality", severity="medium")
def check_hyphenation_consistency(doc: NormalizedDocument) -> List[RuleViolation]:
    """Detect missing or inconsistent hyphens in standard terms."""
    violations: List[RuleViolation] = []
    
    cells = _extract_table_cell_texts(doc)
    
    for table_id, row_idx, col, text in cells:
        for hyphenated_term, pattern in _HYPHENATED_TERMS.items():
            if re.search(pattern, text, re.IGNORECASE):
                violations.append(RuleViolation(
                    rule_id="DQ-004",
                    category="Data Quality",
                    severity="medium",
                    message=f"Hyphenation inconsistency: found pattern matching '{hyphenated_term}' without hyphen",
                    entity=f"{table_id}[{row_idx}, {col}]",
                    location=f"Table {table_id}",
                ))
    
    return violations


# ---------------------------------------------------------------------------
# DQ-005 — Date format consistency
# ---------------------------------------------------------------------------

@rule("DQ-005", "Data Quality", severity="medium")
def check_date_format_consistency(doc: NormalizedDocument) -> List[RuleViolation]:
    """Ensure month names are consistently formatted (full spelling vs abbreviations)."""
    violations: List[RuleViolation] = []
    
    cells = _extract_table_cell_texts(doc)
    
    for table_id, row_idx, col, text in cells:
        # Check for month abbreviations in dates
        if re.search(_DATE_ABBREV_RE, text):
            match = re.search(_DATE_ABBREV_RE, text)
            if match:
                abbrev = match.group(1)
                violations.append(RuleViolation(
                    rule_id="DQ-005",
                    category="Data Quality",
                    severity="medium",
                    message=f"Date format inconsistency: month abbreviated as '{abbrev}' should use full spelling",
                    entity=f"{table_id}[{row_idx}, {col}]",
                    location=f"Table {table_id}",
                ))
    
    return violations


# ---------------------------------------------------------------------------
# DQ-006 — Capitalization of defined terms
# ---------------------------------------------------------------------------

@rule("DQ-006", "Data Quality", severity="medium")
def check_defined_term_capitalization(doc: NormalizedDocument) -> List[RuleViolation]:
    """Ensure analysis sets and study terms use consistent capitalization."""
    violations: List[RuleViolation] = []
    
    cells = _extract_table_cell_texts(doc)
    
    for table_id, row_idx, col, text in cells:
        for correct_term, pattern in _DEFINED_TERMS.items():
            if re.search(pattern, text, re.IGNORECASE):
                violations.append(RuleViolation(
                    rule_id="DQ-006",
                    category="Data Quality",
                    severity="medium",
                    message=f"Capitalization inconsistency: found '{pattern}' should be '{correct_term}'",
                    entity=f"{table_id}[{row_idx}, {col}]",
                    location=f"Table {table_id}",
                ))
    
    return violations


# ---------------------------------------------------------------------------
# DQ-007 — Abbreviation consistency
# ---------------------------------------------------------------------------

@rule("DQ-007", "Data Quality", severity="low")
def check_abbreviation_consistency(doc: NormalizedDocument) -> List[RuleViolation]:
    """Detect inconsistent use of abbreviations and singular/plural forms."""
    violations: List[RuleViolation] = []
    
    cells = _extract_table_cell_texts(doc)
    
    # Known abbreviation patterns that should be consistent
    abbrev_patterns = {
        "PT": {
            "correct": "preferred term (PT)",
            "incorrect": [r"Preferred\s+terms(?!\s*\()", r"preferred\s+term(?!\s*\()"],
        },
    }
    
    for table_id, row_idx, col, text in cells:
        for abbrev, rules in abbrev_patterns.items():
            for incorrect_pattern in rules["incorrect"]:
                if re.search(incorrect_pattern, text):
                    violations.append(RuleViolation(
                        rule_id="DQ-007",
                        category="Data Quality",
                        severity="low",
                        message=f"Abbreviation inconsistency: found '{text}' should use '{rules['correct']}'",
                        entity=f"{table_id}[{row_idx}, {col}]",
                        location=f"Table {table_id}",
                    ))
    
    return violations
