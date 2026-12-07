# Architecture

Two pipelines share three stores.

```mermaid
flowchart TB
    subgraph Clients
        UI[Streamlit UI]
        CLI[curl / scripts]
    end
    UI --> API
    CLI --> API
    API[FastAPI: API-key auth, role checks, validation]

    subgraph Ingestion [Offline: ingestion]
        L[Loader: PDF / DOCX / TXT] --> M[Metadata extraction]
        M --> C[Section-aware chunker]
        C --> E[Embedder]
        E --> IX[Indexer]
        IX --> V[Version linker]
    end

    subgraph QA [Online: LangGraph workflow]
        G[Input guard] --> AF[Access filter]
        AF --> R{Router}
        R -->|question| RET[Hybrid retrieve + rerank]
        RET --> VC[Version and conflict check]
        VC --> EC[Evidence check]
        EC --> CO[Composer: LLM or extractive]
        CO --> GV[Grounding verifier]
        R -->|comparison| CMP[Clause comparison]
        GV --> F[Finalize: response + audit record]
        CMP --> F
    end

    API --> L
    API --> G
    IX --> REG[(Registry: SQLite)]
    IX --> VEC[(Vector index: ChromaDB)]
    V --> REG
    AF --> REG
    RET --> VEC
    RET --> REG
    F --> AUD[(Audit + feedback: SQLite)]
    EVAL[Evaluation runner] --> G
```

Only two steps may call a language model: the composer and the optional rewrite of a comparison
summary. Authentication, authorisation, retrieval, version resolution, the evidence decision,
citation building and verification are deterministic Python.

## 1. Ingestion (FR-01)

`src/ingestion/indexer.py` runs: load, extract metadata, chunk, embed, store, link versions.

**Loading** (`loader.py`). PDF text comes from PyMuPDF block by block with page numbers; lines that
repeat on every page and `Page n of m` footers are dropped. DOCX paragraphs are read in document
order, heading styles are kept as headings and table rows become `cell | cell | cell` lines. Plain
text and Markdown are read as they are. All three produce the same shape: one clause, heading or
paragraph per logical line, with hard line wraps rejoined. Files with no extractable text (scanned
PDFs) are rejected with a clear message.

**Metadata** (`metadata.py`). Title, version, effective date, approval status, owner, document id,
classification and "Supersedes" are read from the first lines of the document with patterns.
Governance fields the admin supplies at upload (or in `manifest.json`) take precedence, and a
disagreement between the two is recorded as a warning. Three rules matter for compliance:

- nothing is guessed: a value that is not stated is the string `unknown`;
- no LLM is involved, so a version or date cannot be invented;
- an ambiguous date such as `03/04/2026` is stored as `unknown` with a warning rather than interpreted.

Each field records where it came from (`document`, `admin`, `filename`, `unknown`).

**Duplicate and replacement handling.** Files are hashed (SHA-256). An identical file is skipped. A
different file for the same policy family and version replaces the earlier content and says so.

## 2. Chunking strategy (FR-02)

`chunker.py` splits on structure, not on character count.

1. Headings are detected: Markdown `#`, numbered (`4. Expense Claims`), `Section 4: ...`,
   `Appendix A`, all-caps lines, and lettered sub-headings (`a. *Rotation requirements*`).
2. A section that fits in 260 words (about 350 tokens) is one chunk. Policy sections usually do,
   which keeps a clause together with the sibling clauses that qualify it.
3. A longer section is split at clause boundaries, never inside a clause, with one clause of
   overlap (up to 40 words). A single oversized clause is split at sentence boundaries.
4. The lines before the first heading become a "Document header" chunk, so questions about
   effective date or owner can be answered and cited.

Every chunk keeps its section number and title, clause range, page span, word count and a content
hash. The text that is embedded and keyword-indexed is the passage prefixed with the document title,
version and section heading, because a clause like "Claims must be submitted within 15 days" does
not itself say that it is about travel expenses.

Why not fixed-size windows: they cut clauses in half and lose the section a sentence belongs to, and
then a citation can only say "somewhere in this document".

## 3. Retrieval design (FR-02, FR-07)

```
question -> access filter -> [vector search (top 10)] + [BM25 (top 10)] -> RRF -> rerank -> version check -> top 5
```

- **Access filter first** (`access_filter.py`): the role's visibility labels select the permitted
  documents. Everything after this point only ever sees those.
- **Vector search** (`vector_search.py`, `storage/vector_store.py`): cosine similarity in ChromaDB
  with a `doc_id IN (permitted)` filter inside the query. Embeddings: `all-MiniLM-L6-v2`, 384
  dimensions, run locally. If the model cannot be loaded, a deterministic hashing embedder is used
  so the prototype runs offline; the index records which embedder built it and refuses another.
- **Keyword search** (`keyword_search.py`): BM25 over the same chunks, built per visibility set.
  Exact terms such as "per diem", clause numbers and document ids are where embeddings are weakest.
- **Fusion** (`hybrid.py`): Reciprocal Rank Fusion, `score = sum 1 / (60 + rank)`. It uses ranks
  only, so cosine and BM25 scores never need calibrating against each other.
- **Rerank** (`reranker.py`): 0.55 x IDF-weighted coverage of the question's terms + 0.25 x cosine
  + 0.20 x fused rank. Coverage counts terms found in the passage fully and terms found only in its
  heading or document title at 0.6. Words that describe the kind of answer ("limit", "deadline",
  "maximum") are discounted, because the evidence need not repeat them.

Passages that share wording with the question but are about something else score low on coverage
of the question's specific terms, which is how "irrelevant similar wording" is kept out of the
evidence. A cross-encoder reranker would be the natural upgrade; the deterministic scorer keeps the
prototype reproducible and free of another model download.

## 4. Version handling (FR-04)

**At ingestion** (`versioning.py`) every policy family gets a lifecycle per document:

| Lifecycle | Meaning |
|---|---|
| `current` | approved, effective, not superseded: the version answers come from |
| `superseded` | another approved, effective version explicitly supersedes it (or it is declared superseded) |
| `draft` | not approved; never used unless explicitly asked for by someone allowed to see it |
| `not_yet_effective` | approved, effective date in the future |
| `unknown` | no approval status; usable, always flagged |
| `conflict` | several approved versions that cannot be ordered: flagged, not chosen between |

The newest file is not automatically current. In the sample corpus v3.0 of the travel policy is
newer than v2.0 but is a draft, so v2.0 stays current. If two approved versions have no
"Supersedes" link, the later effective date wins and the inference is flagged; if dates cannot
decide, both are marked `conflict`.

**At query time** (`pipeline/nodes/version_check.py`):

- superseded, draft and not-yet-effective passages are removed from the evidence, and the answer
  says which versions were not used;
- if the user names a version ("version 1", "the draft", "the previous version"), only that version
  of that policy is used and the answer is flagged `SUPERSEDED` or `DRAFT`;
- if a named version is not available to the user, the assistant says so instead of answering from
  another version;
- **contradictions:** when sentences from two different documents both answer the question but give
  different amounts or time limits, they are not merged. Two current documents: status `conflict`,
  both statements shown with citations and the policy owners named. A current document against one
  of unknown status: the answer comes from the current one and the other is attached as a flagged,
  cited alternative.

## 5. Answering and grounding (FR-03, FR-06)

**Evidence check** (`evidence_check.py`). Each clause of the remaining passages is scored against
the question. A clause is answer evidence when it covers at least 60% of the question's
(IDF-weighted) terms and, in strict mode, every specific term of the question appears in the clause
or its heading. If no clause qualifies the assistant abstains and reports the closest passage and
what it says nothing about. A question with no topic words ("What is the limit?") gets a clarifying
question listing documents the user may see.

**Composer** (`composer.py`).

- With Ollama: the model receives only the question and up to five authorised passages that passed
  the version check, and must return JSON in which every claim names its passage and quotes it verbatim. It may
  declare the question unanswerable.
- Without Ollama, or when the model's output is unusable: the extractive composer answers with the
  best-supported policy sentences themselves.

**Grounding verifier** (`grounding_verifier.py`). A claim is kept only if (1) its passage is in
this request's evidence, (2) its quote occurs in that passage, (3) every number in the claim occurs
in that passage and (4) at least 60% of its content words do. Failed claims are dropped and
counted in a warning; if none survive, the user gets an abstention. Citations are then built from
the registry, so a citation can only point at a passage that exists and was retrieved.

## 6. Clause comparison (FR-05)

`src/comparison/`:

1. **resolve_targets**: from document ids, or from the question ("compare travel policy v1 and v2
   on claims", "what changed in the travel policy", "compare X and Y on Z"), using only documents
   the caller may see. Two versions of one policy, the current version against the one it
   superseded, or the representative documents of two policies.
2. **align**: each document is split into clauses; with a topic, only clauses covering it are kept.
   Clauses are paired greedily by similarity of their subject terms (amounts excluded), with a bonus
   for matching section and clause number.
3. **diff**: paired clauses are `unchanged` or `changed` (with extracted changes such as
   `30 days -> 15 days`); unpaired ones are `only_in_a` / `only_in_b`.
4. **summarize**: a template summary plus the list of differences, each with the exact text and a
   citation on both sides. An LLM rewrite of the summary is accepted only if it introduces no number
   that is not in the cited clauses.

Superseded and draft sides are labelled in the warnings. Pasted excerpts can be compared too and are
labelled as not verified against the index.

## 7. Storage

| Store | Technology | Holds |
|---|---|---|
| Registry | SQLite (`data/index/registry.sqlite`) | Document metadata, lifecycle, visibility, chunk text and locations, index version, embedder name |
| Vector index | ChromaDB (`data/index/chroma`) | Chunk embeddings with `doc_id` and visibility |
| Audit | SQLite (`data/index/audit.sqlite`) | Requests with retrieved passages, answers, citations, versions of index and models; feedback |

The index version changes whenever the corpus changes and is stored on every audit record, together
with passage hashes, so a reviewer can tell whether an answer was produced from the same sources
they are looking at.

## 8. Design choices

| Choice | Reason |
|---|---|
| Local embeddings and local LLM | Policy text does not leave the machine |
| Deterministic guards around the model | Access, versions and citations must not depend on model behaviour |
| Extractive fallback | The prototype stays usable, testable and reproducible with no model at all |
| SQLite + ChromaDB | Zero-setup persistence that is easy to inspect in a review |
| LangGraph | The workflow is explicit: each requirement is a named node with a conditional exit to an abstention |
| One visibility label per document | The simplest model that meets "document-level visibility"; see the security assumptions for its limits |
