"""Discovery of source references in CSR text.

Handles the common conventions found beneath in-text tables/figures:

    Source: Table 15.2.1.1
    Sources: Table 15.2.1.1; Listing 16.2.3
    Source: Figure 14.1.2 and Table 14.1.3
    Source: Tables 15.10.3.1 and 15.10.3.2
    (Source: Table 15.8.3.1)
"""

import re
from typing import List, Optional

from .normalizer import normalize_text
from .schemas import ObjectType, SourceReference

# A line that introduces source citations.
_SOURCE_LINE_RE = re.compile(
    r"(?:Document\s+)?Sources?\s*[:\u2013\u2014\-]\s*(.+)", re.IGNORECASE
)

# Individual citations inside a source line: "Table 15.2.1.1", "Listing 16.2.3"
_REF_RE = re.compile(
    r"\b(Tables?|Figures?|Listings?|Appendix)\s+(\d+(?:\.\d+)*[a-z]?)",
    re.IGNORECASE,
)

# Bare number that follows a conjunction/separator, inheriting the type from the
# preceding reference: "Tables 15.10.3.1 and 15.10.3.2", "Tables 1.1; 1.2, 1.3"
_BARE_NUM_RE = re.compile(
    r"(?:,\s*|\band\b\s*|;\s*)(\d+(?:\.\d+)*[a-z]?)\b"
)

_TYPE_MAP = {
    "table": ObjectType.TABLE,
    "tables": ObjectType.TABLE,
    "figure": ObjectType.FIGURE,
    "figures": ObjectType.FIGURE,
    "listing": ObjectType.LISTING,
    "listings": ObjectType.LISTING,
    "appendix": ObjectType.LISTING,  # appendix listings resolve like listings
}


def is_source_line(text: str) -> bool:
    """True if the paragraph contains a 'Source:' citation."""
    return bool(_SOURCE_LINE_RE.search(normalize_text(text)))


def extract_source_references(text: str) -> List[SourceReference]:
    """Extract every source reference from a 'Source:' line.

    Handles both typed refs ('Table 15.2.1.1') and bare numbers that
    follow a conjunction or separator, inheriting the type from the
    preceding typed ref:

        Source: Tables 15.10.3.1 and 15.10.3.2
        Source: Table 15.2.1.1; 15.2.1.2, 15.2.1.3

    Returns an empty list when the text is not a source line. References
    are returned in document order, deduplicated.
    """
    text = normalize_text(text)
    m = _SOURCE_LINE_RE.search(text)
    if not m:
        return []

    payload = m.group(1)

    # Step 1: find all typed refs with their positions
    typed_matches = list(_REF_RE.finditer(payload))

    refs: List[SourceReference] = []
    seen: set = set()

    for i, ref_match in enumerate(typed_matches):
        ref_type = _TYPE_MAP[ref_match.group(1).lower()]
        number = ref_match.group(2)
        type_label = ref_match.group(1).rstrip("s").capitalize()

        key = (ref_type, number)
        if key not in seen:
            seen.add(key)
            refs.append(SourceReference(
                ref_type=ref_type,
                number=number,
                raw=ref_match.group(0),
            ))

        # Step 2: scan the gap between this typed ref and the next for
        # bare numbers separated by "and", ",", or ";"
        gap_start = ref_match.end()
        gap_end = typed_matches[i + 1].start() if i + 1 < len(typed_matches) else len(payload)
        gap = payload[gap_start:gap_end]

        for bare in _BARE_NUM_RE.finditer(gap):
            bare_num = bare.group(1)
            bare_key = (ref_type, bare_num)
            if bare_key not in seen:
                seen.add(bare_key)
                refs.append(SourceReference(
                    ref_type=ref_type,
                    number=bare_num,
                    raw=f"{type_label} {bare_num}",
                ))

    return refs


def extract_caption(text: str) -> Optional[dict]:
    """Parse a table/figure/listing caption like 'Table 14.1.2: Demographics'.

    Returns {"object_type", "number", "title", "display_id"} or None.
    """
    text = normalize_text(text)
    m = re.match(
        r"^(Table|Figure|Listing)\s+(\d+(?:\.\d+)*[a-z]?)\s*[:.\-]?\s*(.*)$",
        text,
        re.IGNORECASE,
    )
    if not m:
        return None
    obj_type = _TYPE_MAP[m.group(1).lower()]
    number = m.group(2)
    return {
        "object_type": obj_type,
        "number": number,
        "title": m.group(3).strip(),
        "display_id": f"{m.group(1).capitalize()} {number}",
    }
