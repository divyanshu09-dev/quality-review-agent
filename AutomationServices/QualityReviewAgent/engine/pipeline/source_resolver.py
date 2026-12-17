"""Resolution of source references to files in the source TFL directory.

The resolver indexes the configured directories once, then matches each
reference against filenames tolerantly: spacing, underscores, hyphens,
case, and extension differences are all accepted. Ambiguity and fuzziness
lower the reported match quality instead of failing silently.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .schemas import ObjectType, SourceReference

# Preferred extraction formats, best first.
_EXT_PREFERENCE = [".pdf", ".rtf", ".docx"]

# Filename prefixes that imply an object type, e.g. "t-demog" or "fig_14_1".
_TYPE_PREFIXES = {
    ObjectType.TABLE: ("table", "tab", "t-", "t_"),
    ObjectType.FIGURE: ("figure", "fig", "f-", "f_", "g-", "g_"),
    ObjectType.LISTING: ("listing", "list", "l-", "l_"),
}


@dataclass
class ResolvedSource:
    reference: SourceReference
    path: Path
    match_quality: float  # 1.0 = unambiguous exact number match
    candidates: List[Path]  # other plausible files, for debug output


def _normalize_number(number: str) -> str:
    """Canonical form of a TFL number: separators collapsed to dots."""
    return re.sub(r"[\s_\-]+", ".", number.strip()).strip(".").lower()


def _numbers_in_filename(stem: str) -> List[str]:
    """All dotted/underscored/hyphenated number sequences in a filename stem."""
    found = []
    for m in re.finditer(r"\d+(?:[._\-]\d+)*[a-z]?", stem.lower()):
        found.append(_normalize_number(m.group(0).replace("_", ".").replace("-", ".")))
    return found


class SourceResolver:
    def __init__(self, source_dirs: Sequence[Path]):
        self.source_dirs = [Path(d) for d in source_dirs]
        self._files: List[Path] = []
        self.refresh()

    def refresh(self) -> None:
        """Re-scan the source directories."""
        files: List[Path] = []
        for d in self.source_dirs:
            if not d.exists():
                continue
            for f in sorted(d.rglob("*")):
                if f.is_file() and f.suffix.lower() in _EXT_PREFERENCE and not f.name.startswith(("~$", ".")):
                    files.append(f)
        self._files = files

    @property
    def indexed_files(self) -> List[Path]:
        return list(self._files)

    def resolve(self, ref: SourceReference) -> Optional[ResolvedSource]:
        """Find the best file for a source reference, or None."""
        target_number = _normalize_number(ref.number)
        if not target_number:
            return None

        exact: List[Path] = []
        partial: List[Path] = []

        for f in self._files:
            detected_type = next(
                (object_type for object_type, prefixes in _TYPE_PREFIXES.items()
                 if f.stem.lower().startswith(prefixes)),
                None,
            )
            if detected_type is not None and detected_type != ref.ref_type:
                continue
            numbers = _numbers_in_filename(f.stem)
            if target_number in numbers:
                exact.append(f)
            elif any(n.startswith(target_number + ".") or target_number.startswith(n + ".")
                     for n in numbers if n):
                partial.append(f)

        candidates = exact or partial
        if not candidates:
            return None

        ranked = sorted(candidates, key=lambda f: self._rank(f, ref))
        quality = 1.0 if exact else 0.6
        if len(ranked) > 1:
            # Multiple files matched the same number — prefer type-consistent
            # ones but report reduced confidence.
            quality = min(quality, 0.8 if exact else 0.5)

        return ResolvedSource(
            reference=ref,
            path=ranked[0],
            match_quality=quality,
            candidates=ranked[1:5],
        )

    def _rank(self, f: Path, ref: SourceReference) -> tuple:
        """Sort key: type-consistent prefix first, then preferred extension."""
        stem = f.stem.lower()
        prefixes = _TYPE_PREFIXES.get(ref.ref_type, ())
        type_match = 0 if stem.startswith(prefixes) or ref.ref_type.value in stem else 1
        ext = f.suffix.lower()
        ext_rank = _EXT_PREFERENCE.index(ext) if ext in _EXT_PREFERENCE else len(_EXT_PREFERENCE)
        return (type_match, ext_rank, len(stem))


def build_source_map(
    references: Dict[str, List[str]],
    resolutions: Dict[str, Optional[ResolvedSource]],
    project_root: Path,
) -> list:
    """Build SourceMapEntry dicts from resolution results.

    Args:
        references: display reference -> list of object_ids using it.
        resolutions: display reference -> ResolvedSource or None.
        project_root: paths in the response are made relative to this.
    """
    from .schemas import SourceMapEntry

    entries = []
    for display, object_ids in references.items():
        resolved = resolutions.get(display)
        if resolved:
            try:
                rel = str(resolved.path.relative_to(project_root))
            except ValueError:
                rel = str(resolved.path)
            entries.append(SourceMapEntry(
                reference=display,
                resolved=resolved.match_quality == 1.0,
                file_name=resolved.path.name if resolved.match_quality == 1.0 else None,
                file_path=rel if resolved.match_quality == 1.0 else None,
                candidate_files=[path.name for path in [resolved.path, *resolved.candidates]]
                if resolved.match_quality < 1.0 else [],
                match_quality=resolved.match_quality,
                used_by_objects=object_ids,
            ))
        else:
            entries.append(SourceMapEntry(
                reference=display,
                resolved=False,
                used_by_objects=object_ids,
            ))
    return entries
