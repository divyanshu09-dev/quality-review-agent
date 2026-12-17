# Architecture Overview

## High-Level Architecture

```mermaid
graph TD
    A[Regulatory Document] --> B[Table Extraction Module]
    C["Source Files (PDF/RTF/Word)"] --> D[Source Extraction Module]

    B --> E[Table Normalization]
    D --> E

    E --> F[Mapping Engine]
    F --> G[Comparison Engine]

    G --> H[Discrepancy Detector]
    H --> I[Output Generator]

    I --> J[Annotated Document / Report]