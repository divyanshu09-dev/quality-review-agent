"""Rules: Text and Statistics (TS-*)

TS-004  Every abbreviation defined in the List of Abbreviations must appear in
        the document body text.  Abbreviation-like tokens found in body text
        that are not defined are also flagged.
TS-005  If an abbreviation is first defined under a table/figure, ensure the
    document body also defines it at first mention.
"""

import re
from typing import List, Set

from ..parser.schema import NormalizedDocument
from .registry import rule
from .violation import RuleViolation

# Uppercase token pattern — 2 to 12 chars, letters only or with digits/hyphens
_ABBREV_TOKEN_RE = re.compile(r"\b([A-Z][A-Z\d\-]{1,11})\b")

# Common all-caps words that are NOT abbreviations and should be ignored
_STOPWORDS: Set[str] = {
    "I", "II", "III", "IV", "VI", "VII", "VIII", "IX", "XI",   # Roman numerals
    "IN", "IS", "IT", "TO", "OF", "OR", "AT", "BY", "BE",       # English words
    "NO", "ON", "AS", "AN", "DO", "SO", "IF", "UP", "US",
    "AND", "THE", "FOR", "NOT", "BUT", "ALL", "ARE", "WAS",
    "HAS", "HAD", "ITS", "FROM", "WITH", "THAT", "THIS", "WILL",
    "WERE", "HAVE", "BEEN", "THEY", "BOTH", "EACH", "SUCH",
    "GCP", "ICH",  # universal pharma acronyms — not typically listed per study
}


def _extract_abbrev_tokens(text: str) -> Set[str]:
    """Extract candidate abbreviation tokens from a block of text."""
    return {
        m.group(1)
        for m in _ABBREV_TOKEN_RE.finditer(text)
        if m.group(1) not in _STOPWORDS
    }


# ---------------------------------------------------------------------------
# TS-004 — Abbreviation coverage
# ---------------------------------------------------------------------------

@rule("TS-004", "Text and Statistics", severity="medium")
def check_abbreviation_coverage(doc: NormalizedDocument) -> List[RuleViolation]:
    """Every defined abbreviation must appear in the document body text,
    and every abbreviation-like token in the body must be defined."""
    violations: List[RuleViolation] = []

    defined_terms = {a.term for a in doc.abbreviations}
    body_tokens = _extract_abbrev_tokens(doc.body_text)

    # Direction 1: defined but never used
    for abbrev in doc.abbreviations:
        if abbrev.term not in body_tokens:
            violations.append(RuleViolation(
                rule_id="TS-004",
                category="Text and Statistics",
                severity="low",
                message="'%s' is defined in the List of Abbreviations but not found in the document text" % abbrev.term,
                entity=abbrev.term,
                location="List of Abbreviations",
            ))

    # Direction 2: used in text but not defined
    for token in sorted(body_tokens):
        if token not in defined_terms:
            violations.append(RuleViolation(
                rule_id="TS-004",
                category="Text and Statistics",
                severity="medium",
                message="'%s' appears in the document text but is not defined in the List of Abbreviations" % token,
                entity=token,
            ))

    return violations


@rule("TS-005", "Text and Statistics", severity="medium")
def check_table_footer_abbrev_defined_in_body(doc: NormalizedDocument) -> List[RuleViolation]:
    """Abbreviations first introduced in table/footer context must be defined in body text."""
    violations: List[RuleViolation] = []
    if not doc.body_text:
        return violations

    for abbrev in doc.abbreviations:
        origin = (abbrev.first_mention or "").lower()
        if "abbreviation" in origin:
            continue
        if "table" not in origin and "figure" not in origin and "footer" not in origin:
            continue

        explicit_defs = [
            re.compile(rf"\b{re.escape(abbrev.term)}\s*=\s*[^.;]+", re.IGNORECASE),
            re.compile(rf"\b{re.escape(abbrev.term)}\b\s*\([^)]{{3,}}\)", re.IGNORECASE),
            re.compile(rf"\b{re.escape(abbrev.term)}\b\s*[-:]\s*[^.;]+", re.IGNORECASE),
        ]
        if not any(p.search(doc.body_text) for p in explicit_defs):
            violations.append(RuleViolation(
                rule_id="TS-005",
                category="Text and Statistics",
                severity="medium",
                message=(
                    "'%s' is first defined under a table/figure but has no explicit definition in main text"
                    % abbrev.term
                ),
                entity=abbrev.term,
                location=abbrev.first_mention,
            ))

    return violations
