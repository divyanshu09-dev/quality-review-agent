from QualityReviewAgent.engine.pipeline.normalizer import (
    normalize_cell,
    normalize_for_match,
    normalize_label,
    normalize_text,
    parse_n_values,
    parse_numbers,
)


class TestNormalizeText:
    def test_collapses_whitespace(self):
        assert normalize_text("  12   (60.0%) ") == "12 (60.0%)"

    def test_unicode_dashes_and_nbsp(self):
        assert normalize_text("10–20\xa0mg") == "10-20 mg"

    def test_minus_sign(self):
        assert normalize_text("−2.5") == "-2.5"

    def test_none_and_empty(self):
        assert normalize_text(None) == ""
        assert normalize_text("") == ""


class TestNormalizeForMatch:
    def test_case_insensitive(self):
        assert normalize_for_match("Female") == normalize_for_match("FEMALE")

    def test_strips_footnote_markers(self):
        assert normalize_for_match("20.1*") == normalize_for_match("20.1")
        assert normalize_for_match("Placebo†") == normalize_for_match("Placebo")


class TestNormalizeLabel:
    def test_strips_n_annotation(self):
        assert normalize_label("Placebo (N=20)") == normalize_label("Placebo (N=21)")

    def test_trailing_punctuation(self):
        assert normalize_label("Female, n (%):") == normalize_label("Female n (%)")


class TestParseNumbers:
    def test_plain_and_decimal(self):
        nums = parse_numbers("27.0 (2.4)")
        assert [(n.value, n.decimals) for n in nums] == [(27.0, 1), (2.4, 1)]

    def test_percent_flag(self):
        nums = parse_numbers("12 (60.0%)")
        assert nums[0].is_percent is False
        assert nums[1].is_percent is True
        assert nums[1].value == 60.0

    def test_thousands_separator(self):
        nums = parse_numbers("1,234.5")
        assert nums[0].value == 1234.5

    def test_comparator(self):
        nums = parse_numbers("<0.001")
        assert nums[0].comparator == "<"
        assert nums[0].value == 0.001

    def test_precision_metadata(self):
        assert parse_numbers("23%")[0].decimals == 0
        assert parse_numbers("23.0%")[0].decimals == 1


class TestNValues:
    def test_extracts_n(self):
        assert parse_n_values("Drug A (N=20)") == [20]
        assert parse_n_values("n = 19") == [19]

    def test_cell_n_values(self):
        cell = normalize_cell("Drug A\n(N=20)")
        assert cell.n_values == [20]
        assert cell.normalized == "Drug A (N=20)"
        assert cell.original == "Drug A\n(N=20)"
