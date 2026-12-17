# MVP Definition (PoC)

## Objective
Demonstrate that an AI-assisted system can accurately compare tables in regulatory documents against source tables and identify discrepancies.

---

## In Scope (MVP)

- Compare a single document table against 1–2 source tables
- Detect:
  - Cell value differences
  - Missing rows/columns
- Generate:
  - Simple discrepancy report
  - Basic annotation (no full tracked changes required)
- Support:
  - RTF + Word input (PDF optional in Phase 1)

---

## Out of Scope (MVP)

- Full Word add-in UI
- Complex figure handling
- Multi-source aggregation logic (beyond basic)
- Integration with enterprise systems (SharePoint, etc.)
- Full compliance certification

---

## Success Criteria

- ≥90% accuracy on test sample datasets
- Detects common discrepancies (cell, row removal)
- Produces interpretable output for human reviewers
- Demonstrates measurable time savings vs manual review

---

## Demo Scenario

1. Input:
   - Regulatory document table
   - Corresponding source file(s)
2. Output:
   - Differences highlighted
   - Summary report
3. Reviewer validates results

---

## MVP Architecture (Simplified)

- Parsing module (extract tables)
- Mapping module (source linking)
- Comparison engine
- Output generator (diff report)

---

## Risks

- Table normalization complexity
- Poor source mapping
- High variability in formatting
