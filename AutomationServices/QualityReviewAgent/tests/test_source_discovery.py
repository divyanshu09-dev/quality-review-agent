from QualityReviewAgent.engine.pipeline.schemas import ObjectType
from QualityReviewAgent.engine.pipeline.source_discovery import (
    extract_caption,
    extract_source_references,
    is_source_line,
)


class TestExtractSourceReferences:
    def test_single_table(self):
        refs = extract_source_references("Source: Table 15.2.1.1")
        assert len(refs) == 1
        assert refs[0].ref_type == ObjectType.TABLE
        assert refs[0].number == "15.2.1.1"
        assert refs[0].display == "Table 15.2.1.1"

    def test_multiple_references_semicolon(self):
        refs = extract_source_references("Sources: Table 15.2.1.1; Listing 16.2.3")
        assert [(r.ref_type, r.number) for r in refs] == [
            (ObjectType.TABLE, "15.2.1.1"),
            (ObjectType.LISTING, "16.2.3"),
        ]

    def test_figure_reference(self):
        refs = extract_source_references("Source: Figure 14.1.2")
        assert refs[0].ref_type == ObjectType.FIGURE
        assert refs[0].number == "14.1.2"

    def test_and_separated(self):
        refs = extract_source_references("Source: Table 1.2 and Table 1.3")
        assert [r.number for r in refs] == ["1.2", "1.3"]

    def test_case_insensitive_and_nbsp(self):
        refs = extract_source_references("source: table\xa015.2.1")
        assert len(refs) == 1
        assert refs[0].number == "15.2.1"

    def test_deduplicates(self):
        refs = extract_source_references("Source: Table 1.2, Table 1.2")
        assert len(refs) == 1

    def test_not_a_source_line(self):
        assert extract_source_references("Results are shown in Table 14.1.") == []
        assert not is_source_line("Adverse events were mild.")

    def test_parenthesized(self):
        refs = extract_source_references("(Source: Table 15.8.3.1)")
        assert refs[0].number == "15.8.3.1"


class TestExtractCaption:
    def test_table_caption(self):
        c = extract_caption("Table 14.1.2: Demographic Characteristics")
        assert c["object_type"] == ObjectType.TABLE
        assert c["number"] == "14.1.2"
        assert c["title"] == "Demographic Characteristics"
        assert c["display_id"] == "Table 14.1.2"

    def test_listing_caption(self):
        c = extract_caption("Listing 16.2.3 Participants With Adverse Events")
        assert c["object_type"] == ObjectType.LISTING

    def test_non_caption(self):
        assert extract_caption("The results in this table are final.") is None
