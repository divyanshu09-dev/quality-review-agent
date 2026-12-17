from pathlib import Path

from QualityReviewAgent.engine.pipeline.schemas import ObjectType, SourceReference
from QualityReviewAgent.engine.pipeline.source_resolver import SourceResolver
from typing import List


def ref(number: str, ref_type: ObjectType = ObjectType.TABLE) -> SourceReference:
    return SourceReference(ref_type=ref_type, number=number, raw=f"{ref_type.value} {number}")


def make_files(tmp_path: Path, names: List[str]) -> Path:
    d = tmp_path / "sources"
    d.mkdir(parents=True)
    for n in names:
        (d / n).write_bytes(b"stub")
    return d


def test_exact_filename_match(tmp_path):
    d = make_files(tmp_path, ["Table 15.2.1.1.pdf", "Table 15.2.1.2.pdf"])
    r = SourceResolver([d]).resolve(ref("15.2.1.1"))
    assert r is not None
    assert r.path.name == "Table 15.2.1.1.pdf"
    assert r.match_quality == 1.0


def test_underscore_and_hyphen_variants(tmp_path):
    d = make_files(tmp_path, ["t_15_2_1_1.pdf"])
    r = SourceResolver([d]).resolve(ref("15.2.1.1"))
    assert r is not None
    assert r.path.name == "t_15_2_1_1.pdf"

    d2 = make_files(tmp_path / "h", ["table-14-1-2.pdf"])
    r2 = SourceResolver([d2]).resolve(ref("14.1.2"))
    assert r2 is not None


def test_prefers_pdf_over_rtf(tmp_path):
    d = make_files(tmp_path, ["Table 15.1.rtf", "Table 15.1.pdf"])
    r = SourceResolver([d]).resolve(ref("15.1"))
    assert r.path.suffix == ".pdf"


def test_type_prefix_disambiguates(tmp_path):
    d = make_files(tmp_path, ["f-14.1.2.pdf", "t-14.1.2.pdf"])
    r = SourceResolver([d]).resolve(ref("14.1.2", ObjectType.FIGURE))
    assert r.path.name == "f-14.1.2.pdf"
    assert r.match_quality == 1.0
    r2 = SourceResolver([d]).resolve(ref("14.1.2", ObjectType.TABLE))
    assert r2.path.name == "t-14.1.2.pdf"
    assert r2.match_quality == 1.0


def test_wrong_type_and_non_source_files_cannot_resolve(tmp_path):
    source_dir = make_files(tmp_path, ["Figure 15.1.pdf", "Table 15.1.txt"])
    assert SourceResolver([source_dir]).resolve(ref("15.1")) is None


def test_unresolved_returns_none(tmp_path):
    d = make_files(tmp_path, ["Table 15.2.1.1.pdf"])
    assert SourceResolver([d]).resolve(ref("99.9.9")) is None


def test_no_false_substring_match(tmp_path):
    # "15.2.1.1" must not resolve to "Table 15.2.1.12.pdf"
    d = make_files(tmp_path, ["Table 15.2.1.12.pdf"])
    r = SourceResolver([d]).resolve(ref("15.2.1.1"))
    assert r is None or r.match_quality < 1.0


def test_skips_temp_and_hidden_files(tmp_path):
    d = make_files(tmp_path, ["~$Table 15.1.pdf", ".Table 15.1.pdf"])
    assert SourceResolver([d]).resolve(ref("15.1")) is None


def test_missing_directory_is_tolerated(tmp_path):
    resolver = SourceResolver([tmp_path / "does-not-exist"])
    assert resolver.resolve(ref("1.1")) is None
