"""Source-grounded CSR verification pipeline.

Modules:
    schemas          — Pydantic models for findings and the analyze API response
    normalizer       — deterministic text/number normalization with traceability
    source_discovery — "Source: Table X.X.X" reference extraction
    source_resolver  — reference → source file resolution
    csr_parser       — DOCX target object discovery (tables + captions + source refs)
    pdf_extractor    — source PDF/RTF/DOCX structured extraction abstraction
    diff_engine      — generic target-vs-source grid diffing
    analyze_service  — orchestration: parse → resolve → extract → diff → findings
"""
