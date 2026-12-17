from QualityReviewAgent.engine.pipeline.diff_engine import DiffContext, diff_grids, pick_best_grid
from QualityReviewAgent.engine.pipeline.schemas import FindingCategory, ObjectType, Severity


def ctx() -> DiffContext:
    return DiffContext(
        object_id="Table 14.1",
        object_type=ObjectType.TABLE,
        source_reference="Table 15.8.3.1",
        source_file="Table 15.8.3.1.pdf",
        table_index=0,
    )


HEADER = ["", "Drug A (N=20)"]
SOURCE = [
    HEADER,
    ["Age (years)", ""],
    ["n", "20"],
    ["Mean (SD)", "27.0 (2.4)"],
    ["Sex, n (%)", ""],
    ["Female", "12 (60.0%)"],
    ["Male", "8 (40.0%)"],
]


def categories(findings):
    return [f.category for f in findings]


def test_identical_tables_produce_no_findings():
    assert diff_grids([r[:] for r in SOURCE], SOURCE, ctx()) == []


def test_formatting_only_difference_is_ok():
    target = [r[:] for r in SOURCE]
    target[2] = ["n", " 20 "]  # extra whitespace only
    assert diff_grids(target, SOURCE, ctx()) == []


def test_numeric_mismatch():
    target = [r[:] for r in SOURCE]
    target[3] = ["Mean (SD)", "27.5 (2.4)"]
    findings = diff_grids(target, SOURCE, ctx())
    assert len(findings) == 1
    f = findings[0]
    assert f.category == FindingCategory.NUMERIC_MISMATCH
    assert f.severity == Severity.ERROR
    assert f.target_value_original == "27.5 (2.4)"
    assert f.source_value_original == "27.0 (2.4)"
    # location addresses the Word table cell (incl. header row)
    assert f.target_location.row == 3
    assert f.target_location.col == 1


def test_percentage_precision_mismatch():
    target = [r[:] for r in SOURCE]
    target[5] = ["Female", "12 (60%)"]  # source says 60.0%
    findings = diff_grids(target, SOURCE, ctx())
    assert categories(findings) == [FindingCategory.PRECISION_MISMATCH]
    assert findings[0].severity == Severity.INFO


def test_pure_percentage_mismatch():
    target = [r[:] for r in SOURCE]
    target[5] = ["Female", "12 (65.0%)"]
    findings = diff_grids(target, SOURCE, ctx())
    assert len(findings) == 1
    assert findings[0].category == FindingCategory.NUMERIC_MISMATCH or \
        findings[0].category == FindingCategory.PERCENTAGE_MISMATCH


def test_sample_size_mismatch_in_header():
    target = [r[:] for r in SOURCE]
    target[0] = ["", "Drug A (N=19)"]
    findings = diff_grids(target, SOURCE, ctx())
    assert FindingCategory.SAMPLE_SIZE_MISMATCH in categories(findings)
    sample = next(f for f in findings if f.category == FindingCategory.SAMPLE_SIZE_MISMATCH)
    assert sample.severity == Severity.CRITICAL


def test_missing_row_in_target():
    target = [r[:] for r in SOURCE]
    del target[6]  # drop "Male"
    findings = diff_grids(target, SOURCE, ctx())
    missing = [f for f in findings if f.category == FindingCategory.MISSING_ROW]
    assert len(missing) == 1
    assert "Male" in missing[0].source_value_original


def test_extra_row_in_target():
    target = [r[:] for r in SOURCE]
    target.append(["Other", "1 (5.0%)"])
    findings = diff_grids(target, SOURCE, ctx())
    extra = [f for f in findings if f.category == FindingCategory.EXTRA_ROW]
    assert len(extra) == 1
    assert extra[0].target_value_original == "Other"
    assert extra[0].target_location.row == 7


def test_missing_value_in_target_cell():
    target = [r[:] for r in SOURCE]
    target[2] = ["n", ""]
    findings = diff_grids(target, SOURCE, ctx())
    assert categories(findings) == [FindingCategory.MISSING_VALUE]
    assert findings[0].severity == Severity.ERROR


def test_missing_column():
    source = [
        ["", "Drug A (N=20)", "Placebo (N=21)"],
        ["n", "20", "21"],
    ]
    target = [
        ["", "Drug A (N=20)"],
        ["n", "20"],
    ]
    findings = diff_grids(target, source, ctx())
    missing = [f for f in findings if f.category == FindingCategory.MISSING_COLUMN]
    assert len(missing) == 1
    assert "Placebo" in missing[0].source_value_original


def test_fuzzy_row_label_match_flags_text():
    target = [r[:] for r in SOURCE]
    target[5] = ["Femalee", "12 (60.0%)"]  # typo in label, same data
    findings = diff_grids(target, SOURCE, ctx())
    cats = categories(findings)
    assert FindingCategory.TEXT_MISMATCH in cats
    assert FindingCategory.EXTRA_ROW not in cats  # fuzzy match prevented a false extra-row


def test_same_label_under_different_categories():
    source = [
        HEADER,
        ["Age (years)", ""],
        ["Mean (SD)", "27.0 (2.4)"],
        ["Weight (kg)", ""],
        ["Mean (SD)", "70.0 (5.1)"],
    ]
    target = [r[:] for r in source]
    target[4] = ["Mean (SD)", "71.0 (5.1)"]  # wrong value under Weight only
    findings = diff_grids(target, source, ctx())
    assert len(findings) == 1
    assert findings[0].target_location.row == 4


def test_pick_best_grid_by_label_overlap():
    other = [["", "X"], ["Alpha", "1"], ["Beta", "2"]]
    target = SOURCE
    assert pick_best_grid(target, [other, SOURCE]) is SOURCE


def test_strict_comparison_preserves_cell_context_and_source_evidence():
    source = [["", "Drug A", "Drug B"], ["Female", "12", "8"], ["Male", "8", "12"]]
    target = [["", "Drug B", "Drug A"], ["Female", "12", "8"], ["Male", "12", "8"]]
    context = ctx()
    context.strict_alignment = True
    findings = diff_grids(target, source, context)
    numeric = [finding for finding in findings if finding.category == FindingCategory.NUMERIC_MISMATCH]
    assert len(numeric) == 2
    assert numeric[0].target_location.col == 1
    assert numeric[0].source_location.col == 2
    assert numeric[0].source_location.description == context.source_file
    assert len(context.compared_cells) == 9


def test_strict_comparison_never_assumes_single_column_treatment_identity():
    context = ctx()
    context.strict_alignment = True
    findings = diff_grids([["", "Drug B"], ["n", "20"]], [["", "Drug A"], ["n", "20"]], context)
    assert FindingCategory.ALIGNMENT_ISSUE in categories(findings)
    assert (1, 1) not in context.compared_cells


def test_strict_comparison_reports_unmatched_statistics_and_duplicate_rows():
    context = ctx()
    context.strict_alignment = True
    target = [HEADER, ["Weight", ""], ["Mean (SD)", "70 (5)"], ["n", "20"], ["n", "21"]]
    findings = diff_grids(target, SOURCE, context)
    unverified_rows = {finding.target_location.row for finding in findings
                       if finding.category == FindingCategory.ALIGNMENT_ISSUE and finding.target_location}
    assert {2, 3, 4} <= unverified_rows
    assert (2, 1) not in context.compared_cells
