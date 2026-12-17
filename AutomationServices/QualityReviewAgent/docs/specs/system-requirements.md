# System Requirements

## Overview
The Quality Review Agent for Tables is an AI-assisted system designed to compare tables and figures in regulatory documents against source data to improve accuracy, reduce manual effort, and support human reviewers.

---

## Functional Requirements (FR)

### Table Comparison
- FR1: System must compare tables in regulatory documents with source tables.
- FR2: System must detect discrepancies in:
  - Cell values
  - Row/column structure (including reordered or missing rows/columns)
  - Footnotes (excluding metadata lines)
- FR3: System must support comparison against multiple source tables.

### Source Mapping
- FR4: System must identify source tables using “Source” lines (not document titles).
- FR5: System must support multiple source references per table.
- FR6: System must correctly handle:
  - Reordered rows/columns
  - Removed rows/columns
  - Transformed/aggregated data tables

### File Support
- FR7: System must process source files in:
  - PDF
  - RTF
  - Word (.docx)

### Output & Review
- FR8: System must annotate discrepancies using tracked changes where applicable.
- FR9: System must indicate when a table has been reviewed with no differences.
- FR10: System must generate review outputs including:
  - Differences detected
  - Comments / annotations
  - Pass/Fail status

### Access & Integration
- FR11: System must retrieve source files from:
  - SharePoint
  - Candid
  - GRASP
- FR12: System must respect user permissions when accessing data sources.

### Human-in-the-Loop
- FR13: System must support human validation and not replace reviewer judgment.

---

## Non-Functional Requirements (NFR)

### Performance
- NFR1: System should reduce manual review time significantly.
- NFR2: Comparison processing should be efficient for large regulatory documents.

### Accuracy & Reliability
- NFR3: High accuracy in discrepancy detection is critical.
- NFR4: System should minimize false positives/negatives.

### Compliance & Regulatory
- NFR5: Must comply with GxP and regulated environment requirements.
- NFR6: Must maintain auditability and traceability of outputs.

### Security & Access
- NFR7: Must enforce strict data access controls.
- NFR8: Must not expose restricted/embargoed data outside approved systems.

### Explainability
- NFR9: AI decisions must be explainable and transparent.

### Usability
- NFR10: Must integrate seamlessly into existing Medical Writing / CSD workflows.
- NFR11: Output must be easily interpretable by reviewers.

---

## Constraints

### Technical Constraints
- Must work with non-uniform table structures.
- Must handle formatting differences and macros.
- Cannot rely on table titles for mapping.

### Data Constraints
- Source data may be incomplete or restricted.
- Multiple figures/tables may exist per source file.

### Organizational Constraints
- Developer-only environment during early prototyping.
- No direct exposure of AI tools to end users initially.

### Compliance Constraints
- Must operate within regulated (GxP) environments.
- Must respect data residency and access policies.

---

## Assumptions

- Source references are reliably present in “Source” lines.
- Users will validate outputs before final use.
- Initial scope focuses only on table/figure validation (not narrative text).

---

## Out of Scope (Initial Phase)

- Grammar, style, or abbreviation checks
- Narrative vs table validation
- Full production deployment decisions
- Replacement of human reviewers

---

## Open Questions

- How to handle partial or ambiguous source mapping?
- What is the acceptable threshold for discrepancies?
- How will human feedback be captured and reused?
- What level of automation is allowed under GxP?