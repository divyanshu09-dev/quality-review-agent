"""RTF table extraction via LibreOffice headless conversion to DOCX.

Converts RTF -> DOCX using LibreOffice, then delegates to docx_parser.
"""

import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional, Union

from .docx_parser import parse_docx
from .schema import NormalizedTable


def parse_rtf(filepath: Union[str, Path]) -> List[NormalizedTable]:
    """Parse an RTF file by converting to DOCX and extracting tables.

    Args:
        filepath: Path to the RTF file.

    Returns:
        List of NormalizedTable objects.

    Raises:
        RuntimeError: If LibreOffice is not available or conversion fails.
    """
    filepath = Path(filepath)

    soffice = _find_libreoffice()
    if soffice is None:
        raise RuntimeError(
            "LibreOffice not found. Install with:\n"
            "  macOS: brew install --cask libreoffice\n"
            "  Linux: apt-get install libreoffice\n"
            "  Windows: download from libreoffice.org"
        )

    with tempfile.TemporaryDirectory() as tmpdir:
        cmd = [
            soffice,
            "--headless",
            "--convert-to", "docx",
            "--outdir", tmpdir,
            str(filepath),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            raise RuntimeError(
                f"LibreOffice conversion failed:\n{result.stderr}"
            )

        docx_path = Path(tmpdir) / (filepath.stem + ".docx")
        if not docx_path.exists():
            raise RuntimeError(f"Expected output not found: {docx_path}")

        tables = parse_docx(docx_path)

        for table in tables:
            table.source_id = filepath.name

        return tables


def _find_libreoffice() -> Optional[str]:
    """Find LibreOffice soffice binary on the system."""
    candidates = [
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        "/usr/bin/soffice",
        "/usr/bin/libreoffice",
        "soffice",
    ]
    for path in candidates:
        try:
            subprocess.run(
                [path, "--version"],
                capture_output=True,
                check=True,
                timeout=10,
            )
            return path
        except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
            continue
    return None
