# Quality Review — Deterministic Rules

This file defines deterministic checks implemented in the backend and mapped to Christina's checklist.

## Living Coverage Matrix

This table is meant to stay high-level and easy to update as backend and add-in coverage evolves.

| Check | Deterministic | AI |
|---|---|---|
| Source reference exists for cited table/figure | Y | |
| Source numbering/order consistency in text | Y | |
| Table title match | Y | |
| Population phrase in table title | Y | |
| Column header match | Y | |
| Row heading match | Y | |
| Sample size match in headers / row headings | Y | |
| Cell numeric value match | Y | |
| Cell text/value match | Y | |
| Percentage / decimal precision mismatch | Y | |
| Missing value in target cell | Y | |
| Extra value in target cell | Y | |
| Missing row / section | Y | |
| Missing / fully incorrect column | Y | |
| Fully incorrect row alert | Y | |
| Significant updates required for a table | Y | |
| Primary endpoint / major component table alert | Y | |
| Footnote missing / extra | Y | |
| Abbreviation defined in footnotes | Y | |
| Table/footer abbreviation also defined in body text | Y | |
| Text cites source with no matching artifact | Y | |
| Source artifact not cited in text | Y | |

## Rule Set

| Rule ID | Category | Description | Implementation |
|---|---|---|---|
| META-001 | Metadata | Study ID in target must match source (e.g., AB-CD-123-4567) | comparator/metadata_match.py > _check_study_ids |
| META-002 | Metadata | Sample size (N=) in column header must match source | comparator/metadata_match.py > _check_sample_sizes |
| META-003 | Metadata | Treatment arm names in column header must match source | comparator/metadata_match.py > _check_treatment_arms |
| DATA-001 | Data Cells | Perform 100% QR for all TFL data cells | comparator/numeric_match.py > compare_numeric and comparator/table_coverage_match.py > compare_coverage |
| DATA-002 | Data Cells | If an entire row/column is incorrect, comment on row/column heading | comparator/table_coverage_match.py > compare_coverage |
| DATA-003 | Data Cells | Alert author if significant updates are required to a single table | comparator/table_coverage_match.py > compare_coverage |
| DATA-004 | Data Cells | Alert author if multiple tables require updates | main.py > compare |
| DATA-005 | Data Cells | Alert author if issue with primary endpoint or major component | comparator/table_coverage_match.py > compare_coverage |
| TITLE-001 | Titles/Headings/Footnotes | Perform 100% QR of table title | comparator/table_structure_match.py > _check_title |
| TITLE-002 | Titles/Headings/Footnotes | Verify population is correct in table title | comparator/table_structure_match.py > _check_title |
| HEAD-001 | Titles/Headings/Footnotes | Perform 100% QR of column headings | comparator/table_structure_match.py > _check_column_headers |
| HEAD-002 | Titles/Headings/Footnotes | Perform 100% QR of row headings | comparator/table_structure_match.py > _check_row_headings |
| HEAD-003 | Titles/Headings/Footnotes | Verify N= values are correct in row headings | comparator/table_structure_match.py > _check_row_heading_n_values |
| FOOT-001 | Titles/Headings/Footnotes | Perform 100% QR of footnotes | comparator/table_structure_match.py > _check_footnotes |
| FOOT-002 | Titles/Headings/Footnotes | Ensure footnotes are consistent and complete | comparator/table_structure_match.py > _check_footnotes |
| FOOT-003 | Titles/Headings/Footnotes | Ensure abbreviations in table (except PK abbreviations) are defined in footnotes | comparator/table_structure_match.py > _check_abbreviations_defined |
| FOOT-004 | Titles/Headings/Footnotes | If abbreviation is first defined under a table/figure, ensure also defined in main text at first mention | rules/text_stats.py > check_table_footer_abbrev_defined_in_body |
| TEXT-001 | Text | Verify text references against source docs where applicable | comparator/document_reference_match.py > check_document_references |
| TEXT-002 | Text | Ensure text is supported by in-text tables/figures/TFLs | comparator/document_reference_match.py > check_document_references |
| TEXT-003 | Text | Flag mismatch between text citations and source docs | comparator/document_reference_match.py > check_document_references |
| TEXT-004 | Text | Identify if additional TFL/data source is needed | comparator/document_reference_match.py > check_document_references |
| TEXT-005 | Text | Ensure appropriate data sources are cited in text | comparator/document_reference_match.py > check_document_references |
| TF-001 | Tables/Figures | Ensure in-text tables and figures are consistent with text references | rules/tables_figures.py > check_reference_coverage |
| TF-002 | Tables/Figures | Verify all tables and figures are referenced at least once in text | comparator/document_reference_match.py > check_document_references |
| TF-003 | Tables/Figures | Check tables and figures are numbered correctly | comparator/document_reference_match.py > check_document_references and rules/tables_figures.py > check_numbering_consistency |
