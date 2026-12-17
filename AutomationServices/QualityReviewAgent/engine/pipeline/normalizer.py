"""Deterministic normalization for comparison.

Every function here is pure and keeps the original text reachable: callers
hold the raw string and ask for a normalized view, never the other way
around. Nothing in this module is study- or sponsor-specific.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional

# Unicode characters that commonly differ between Word and SAS/PDF output
# but mean the same thing for comparison purposes.
_CHAR_MAP = {
    " ": " ",   # non-breaking space
    " ": " ",   # figure space
    " ": " ",   # narrow no-break space
    "‐": "-",   # hyphen
    "‑": "-",   # non-breaking hyphen
    "‒": "-",   # figure dash
    "–": "-",   # en dash
    "—": "-",   # em dash
    "−": "-",   # minus sign
    "‘": "'",   # left single quote
    "’": "'",   # right single quote
    "“": '"',   # left double quote
    "”": '"',   # right double quote
    "…": "...",
    "≤": "<=",
    "≥": ">=",
    "×": "x",
    "µ": "u",  # micro sign → ascii u (common in units like µL)
    "μ": "u",  # greek mu → ascii u
}

_FOOTNOTE_MARKER_RE = re.compile(r"(?<=\S)[\*†‡§¶#](?=\s|$)")
_SUPERSCRIPT_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")

# A number, optionally signed, with optional thousands separators, optional
# decimal part, optionally followed by a percent sign.
_NUMBER_RE = re.compile(
    r"(?<![\w.])([<>]=?\s*)?([-+]?\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(\s*%)?"
)

_N_EQUALS_RE = re.compile(r"\b[Nn]\s*=\s*(\d+)\b")


@dataclass
class NumericToken:
    """One number found inside a cell, with formatting metadata preserved."""
    raw: str
    value: float
    decimals: int          # digits after the decimal point as written
    is_percent: bool
    comparator: str = ""   # "<", ">=", etc. when written like "<0.001"

    def equals_value(self, other: "NumericToken") -> bool:
        return abs(self.value - other.value) < 1e-9 and self.comparator == other.comparator


@dataclass
class NormalizedCell:
    """A cell value with its raw form, normalized form, and parsed numbers."""
    original: str
    normalized: str
    numbers: List[NumericToken] = field(default_factory=list)
    n_values: List[int] = field(default_factory=list)  # from "N=xx" patterns

    @property
    def is_empty(self) -> bool:
        return not self.normalized


def normalize_text(text: Optional[str]) -> str:
    """Whitespace + unicode normalization. Case is preserved."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    for src, dst in _CHAR_MAP.items():
        text = text.replace(src, dst)
    text = text.translate(_SUPERSCRIPT_DIGITS)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_for_match(text: Optional[str]) -> str:
    """Aggressive normalization used for equality checks (case-insensitive,
    footnote markers stripped, hyphens→spaces)."""
    text = normalize_text(text)
    text = _FOOTNOTE_MARKER_RE.sub("", text)
    # Normalize hyphens to spaces ("T-cell" == "T cell")
    text = text.replace("-", " ")
    text = re.sub(r"\s+", " ", text)
    return text.lower().strip()


def normalize_label(text: Optional[str]) -> str:
    """Normalize a row/column label for alignment keys.

    Strips trailing punctuation and embedded N= annotations so that
    'Female, n (%)' and 'Female n (%)' or 'Placebo (N=20)' and
    'Placebo (N=21)' still align (the N difference is reported separately).
    """
    text = normalize_for_match(text)
    text = _N_EQUALS_RE.sub("", text)
    text = re.sub(r"\(\s*\)", "", text)        # leftover empty parens
    text = re.sub(r"[,;:.]+$", "", text)
    text = re.sub(r"[,;:]\s", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def parse_numbers(text: str) -> List[NumericToken]:
    """Extract every numeric token from a normalized string."""
    tokens: List[NumericToken] = []
    for m in _NUMBER_RE.finditer(text):
        comparator = (m.group(1) or "").strip()
        int_part = m.group(2)
        dec_part = m.group(3) or ""
        is_percent = bool(m.group(4))
        raw = m.group(0).strip()
        try:
            value = float(int_part.replace(",", "") + dec_part)
        except ValueError:
            continue
        tokens.append(NumericToken(
            raw=raw,
            value=value,
            decimals=len(dec_part) - 1 if dec_part else 0,
            is_percent=is_percent,
            comparator=comparator,
        ))
    return tokens


def parse_n_values(text: str) -> List[int]:
    """Extract sample sizes written as N=xx / n = xx."""
    return [int(m.group(1)) for m in _N_EQUALS_RE.finditer(text)]


def normalize_cell(original: Optional[str]) -> NormalizedCell:
    """Full normalization of one table cell."""
    original = original if original is not None else ""
    normalized = normalize_text(original)
    return NormalizedCell(
        original=original,
        normalized=normalized,
        numbers=parse_numbers(normalized),
        n_values=parse_n_values(normalized),
    )
