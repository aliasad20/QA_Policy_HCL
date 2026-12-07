# Policy Document Q&A and Compliance Evidence Assistant

HCLTech AI Engineer Hackathon, Use Case 2.

Answers policy questions only from authorized, retrieved evidence, with citations. Prefers current approved versions, compares clauses across documents or versions, and abstains when evidence is missing, weak or contradictory.

## Structure

| Folder | Purpose | Requirement |
|---|---|---|
| `src/ingestion/` | Load PDF/DOCX/TXT, extract metadata, link versions, chunk, embed, index | FR-01, FR-02, FR-04 |
| `src/retrieval/` | Access filter, hybrid search (vector + BM25), rerank | FR-02, FR-07 |
| `src/pipeline/` | LangGraph Q&A: version check, evidence check, composer, grounding verifier | FR-03, FR-04, FR-06 |
| `src/comparison/` | Clause comparison: resolve, align, diff, summarize | FR-05 |
| `src/storage/` | Vector index, document registry (SQLite), audit + feedback store | FR-02, FR-04, FR-08 |
| `src/core/` | Config, auth, role-to-visibility mapping | FR-07 |
| `src/api/` | FastAPI endpoints | all |
| `ui/` | Streamlit interface | all |
| `evaluation/` | Test set, runner, metrics, reports | FR-09 |
| `docs/` | Architecture, security assumptions, evaluation report | submission |

## Status

Scaffolding only. Implementation in progress.
