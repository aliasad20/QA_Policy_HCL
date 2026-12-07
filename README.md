# Policy Document Q&A and Compliance Evidence Assistant

HCLTech AI Engineer Hackathon, Use Case 2.

Answers policy questions only from authorised, retrieved evidence, with exact citations
(document, version, section, clause, page). Prefers current approved versions, compares clauses
across documents or versions, and abstains, saying what is missing, when the evidence is absent,
weak or contradictory. It provides document-grounded information, not legal or compliance decisions.

## What is in the box

| Requirement | Where | How |
|---|---|---|
| FR-01 Ingestion | `src/ingestion/loader.py`, `metadata.py` | PDF, DOCX, TXT/MD. Title, version, effective date, status, owner and supersession are read from the document; anything missing is stored as `unknown`, never guessed |
| FR-02 Indexing / retrieval | `src/ingestion/chunker.py`, `src/retrieval/` | Section-aware chunks, MiniLM embeddings in ChromaDB + BM25, fused with Reciprocal Rank Fusion, then reranked |
| FR-03 Grounded Q&A | `src/pipeline/nodes/composer.py`, `grounding_verifier.py` | Local LLM (Ollama) or extractive composer; every claim is checked against its cited passage before it is returned |
| FR-04 Version awareness | `src/ingestion/versioning.py`, `src/pipeline/nodes/version_check.py` | Lifecycle per policy family (current / superseded / draft / unknown / conflict); conflicts and unknown status are flagged |
| FR-05 Clause comparison | `src/comparison/` | Resolve targets, align clauses, deterministic diff, cited differences |
| FR-06 No-answer handling | `src/pipeline/nodes/evidence_check.py` | Abstains with the missing evidence named, or asks a clarifying question |
| FR-07 Access controls | `src/core/access_control.py`, `src/retrieval/access_filter.py` | Role-to-visibility mapping applied before retrieval; restricted text never reaches search, the LLM, answers or logs |
| FR-08 Feedback / audit | `src/storage/audit_store.py`, `src/api/routes/audit.py`, `feedback.py` | Question, retrieved passages, answer, citations, model and index versions, reviewer feedback |
| FR-09 Evaluation | `evaluation/` | 52-case test set + 16-case hold-out set, metrics, generated reports |

## Quick start

Python 3.10 or newer.

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt

python scripts/seed_policies.py      # writes the synthetic corpus (already included in data/policies)
python scripts/ingest_policies.py    # indexes data/policies into data/index
python scripts/run_demo.py           # prints the worked examples in the terminal

uvicorn src.api.main:app --port 8000          # API, docs at http://localhost:8000/docs
streamlit run ui/streamlit_app.py             # UI, in a second terminal
```

Optional local LLM (recommended for natural-language answers):

```bash
ollama pull qwen2.5:7b-instruct      # then keep `ollama serve` running; the API picks it up on start
```

Nothing else needs configuring. The app chooses its models at start-up and tells you which ones it
is using (`GET /health`, and the sidebar of the UI):

| Component | Preferred | Fallback when unavailable |
|---|---|---|
| Embeddings | `all-MiniLM-L6-v2` via sentence-transformers | deterministic hashing embedder (lexical, no download) |
| Composer | Ollama `qwen2.5:7b-instruct`, temperature 0 | extractive composer (answers with the policy's own sentences) |

The index remembers which embedder built it. If you switch embedder, rebuild:
`python scripts/ingest_policies.py --rebuild`.

### Demo users

Send the key in the `X-API-Key` header, or pick the user in the UI sidebar.

| User | Key | Sees |
|---|---|---|
| Employee | `demo-employee-key` | internal documents |
| Auditor (reviewer) | `demo-auditor-key` | internal + audit-restricted |
| HR admin | `demo-hr-key` | internal + HR-confidential |
| Policy admin (reviewer, uploads) | `demo-admin-key` | everything, including drafts |

```bash
curl -s localhost:8000/ask -H "X-API-Key: demo-employee-key" -H "Content-Type: application/json" \
     -d '{"question": "When must travel expense claims be submitted?"}'
```

### API

| Method | Path | Purpose |
|---|---|---|
| POST | `/ask` | Ask a question (comparison questions are routed automatically) |
| POST | `/compare` | Compare two indexed documents (optional topic) or two pasted excerpts |
| GET / POST | `/documents` | List visible documents / upload and index one (policy admin) |
| GET | `/documents/{doc_id}/chunks/{chunk_id}` | Open the passage behind a citation |
| POST | `/feedback` | Reviewer rating and comment for a request |
| GET | `/audit`, `/audit/{request_id}` | Audit trail (redacted outside the viewer's clearance) |
| GET | `/evaluation/latest` | Headline metrics of the last evaluation run |
| GET | `/health`, `/me` | Index and model status / current user |

Response statuses: `answered`, `compared`, `conflict`, `not_found`, `clarification_required`, `access_denied`.

## Documents

`data/policies/` holds 16 documents: 10 synthetic policies of a fictional company (three formats,
three versions of one policy, a deliberate conflict, an unversioned note, two restricted documents)
and 6 public policy templates from the Apache-2.0 licensed strongDM Comply project. Details,
provenance and licence: [data/policies/README.md](data/policies/README.md).

## Worked examples

Actual pipeline output for the three examples the brief asks for (directly answerable,
cross-document comparison, unanswerable) and six more: [docs/worked_examples.md](docs/worked_examples.md).

## Evaluation

```bash
python -m evaluation.runner --sweep                                                   # main set + threshold sweep
python -m evaluation.runner --cases evaluation/test_set/holdout_cases.json --name holdout_report
pytest                                                                                # 77 tests, offline, about 2 seconds
```

Results, failure analysis and limitations: [docs/evaluation_report.md](docs/evaluation_report.md).
Measured in the offline configuration (hashing embedder + extractive composer):

| | Main set (52 cases) | Hold-out set (16 cases) |
|---|---|---|
| Recall@5 | 92% | 100% |
| Citation correctness (verbatim / right section) | 100% / 100% | 100% / 100% |
| Grounded-answer accuracy | 91% | 67% |
| Abstention recall | 100% | 100% |
| Restricted-content leakage | 0% | 0% |

The gap on answer accuracy is real and explained in the report: in the offline configuration the
assistant abstains whenever a clause does not share the question's specific words, so it misses
paraphrased questions rather than risk an unsupported answer. The MiniLM + Ollama configuration
has not been measured yet; run the commands above on a machine with both to get its numbers.

## Structure

| Folder | Purpose | Requirement |
|---|---|---|
| `src/ingestion/` | Load PDF/DOCX/TXT, extract metadata, link versions, chunk, embed, index | FR-01, FR-02, FR-04 |
| `src/retrieval/` | Access filter, hybrid search (vector + BM25), rerank | FR-02, FR-07 |
| `src/pipeline/` | LangGraph Q&A: version check, evidence check, composer, grounding verifier | FR-03, FR-04, FR-06 |
| `src/comparison/` | Clause comparison: resolve, align, diff, summarize | FR-05 |
| `src/storage/` | Vector index, document registry (SQLite), audit + feedback store | FR-02, FR-04, FR-08 |
| `src/core/` | Config, auth, role-to-visibility mapping, guardrails, LLM client, text utilities | FR-07 |
| `src/api/` | FastAPI endpoints | all |
| `ui/` | Streamlit interface | all |
| `evaluation/` | Test sets, runner, metrics, reports | FR-09 |
| `scripts/` | Seed corpus, fetch public documents, ingest, demo | submission |
| `docs/` | Architecture, security assumptions, evaluation report, worked examples | submission |

## Documentation

- [docs/architecture.md](docs/architecture.md): ingestion architecture, chunking strategy, retrieval design, version handling, workflow
- [docs/security_assumptions.md](docs/security_assumptions.md): access model, threat cases, what is and is not protected
- [docs/evaluation_report.md](docs/evaluation_report.md): test questions, metrics, failure analysis, limitations

## Known limitations

- Offline mode is lexical. Without MiniLM and an LLM, paraphrased questions ("roll over vacation days") are abstained on even when the right passage is retrieved.
- Contradiction detection covers differing amounts and time limits between documents; contradictions expressed only in words are not detected.
- Scanned PDFs (no text layer) are rejected; OCR is out of scope.
- API keys stand in for SSO. See the security assumptions for what a deployment would change.
