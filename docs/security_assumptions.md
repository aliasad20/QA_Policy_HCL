# Security assumptions

Scope: a hackathon prototype running on one machine with synthetic and public documents.
This page states what the design protects, how, and what it assumes.

## Access model (FR-07)

Every document has exactly one visibility label. A role sees a document only if the label is in
the role's set (`src/core/access_control.py`).

| Visibility label | Employee | Auditor | HR admin | Policy admin |
|---|---|---|---|---|
| `internal` | yes | yes | yes | yes |
| `audit_restricted` | no | yes | no | yes |
| `hr_confidential` | no | no | yes | yes |
| `draft_restricted` | no | no | no | yes |
| `restricted_unclassified` (no label supplied) | no | no | no | yes |

Rules that follow from it:

1. **Authorisation happens before retrieval.** The access filter builds the set of permitted
   documents first. The vector query carries that set as a filter inside ChromaDB, and the BM25
   index is built only from permitted chunks, separately per visibility set. Restricted text is
   therefore absent from the candidates, the LLM prompt, the answer, the citations and the
   response's list of retrieved passages. It is not filtered out afterwards; it is never fetched.
2. **Term statistics do not leak either.** Because BM25 is built per visibility set, a word that
   occurs only in a restricted document looks, to another role, like a word never seen.
3. **Existence is not confirmed.** Asking for a restricted document, version or passage gives the
   same response as asking for one that does not exist (`not_found`, or HTTP 404 for a passage).
4. **Fail closed.** An unknown role sees nothing. A document uploaded without a recognisable
   visibility label is `restricted_unclassified` until an admin classifies it. A classification
   line inside a document is used only when the admin supplies no label, and the admin's label wins.
5. **The LLM is not a security control.** Access is enforced by deterministic Python around the
   model. If the model obeyed an injected instruction, it would still have no restricted text.

## Logs and audit trail (FR-08)

- Application logs contain identifiers only (request id, user id, role, status, counts). They never
  contain question text, passages or answers. A test asserts this.
- The audit store records the question, the retrieved passages (with content hashes), the answer,
  the citations, the embedder, composer and index version, and reviewer feedback, so an answer can
  be reproduced from recorded sources.
- Each audit record remembers the visibility labels of the passages it contains. A viewer who is
  not cleared for all of them gets the record with question, answer, quotes and passages redacted.
  Reviewers (auditor, policy admin) can list all records; other users only their own.
- Feedback can be given by the person who asked, or by a reviewer who is cleared for the evidence.
- E-mail addresses, phone numbers and long numeric identifiers are masked in questions and
  feedback comments before they are stored.
- `GET /evaluation/latest` returns metrics only. The per-case evaluation files in
  `evaluation/reports/` contain answers to test questions asked as cleared roles, so they should be
  treated like the restricted documents themselves (here those documents are synthetic). The same
  holds for example 8 in `docs/worked_examples.md`, which shows an HR admin's answer.

## Prompt injection

- **From the user:** a pattern check refuses requests that try to override instructions, claim
  authority or ask for restricted material in bulk (`access_denied`). It is an early exit and an
  audit signal; rule 1 above is the actual protection.
- **From documents:** passages are passed to the LLM as delimited, untrusted data, and the system
  prompt says not to follow instructions inside them. More importantly, whatever the model writes
  must survive the grounding verifier: a claim is returned only if its quote occurs in the cited
  passage, its numbers occur there and most of its words do. Text that is not in an authorised
  passage cannot reach the user through an answer.
- Not covered: a malicious document that an admin uploads and labels `internal` can still state
  false policy. The assistant will quote it faithfully, with its version status. Document approval
  is a governance step outside this prototype.

## Source fidelity

- Metadata is extracted with patterns, not an LLM, so versions and effective dates cannot be
  invented. Missing values are `unknown` and flagged in answers that cite the document.
- Citations are constructed from the registry after verification; the model never writes a
  citation itself. Each citation carries a hash of the passage it points to.
- Uploaded files are stored with a SHA-256 content hash; an identical file is not indexed twice,
  and changed content for the same version replaces the old content with a recorded warning.

## Data handling

- Documents, the index and the audit trail stay on the local machine (`data/`).
- Embeddings are computed locally. The LLM is a local Ollama endpoint; no policy text is sent to
  an external service. Changing `OLLAMA_BASE_URL` to a remote host would change that.
- ChromaDB telemetry is disabled.

## Assumptions and what a deployment would change

| Prototype | Deployment |
|---|---|
| API keys in an environment variable map to demo users | SSO / OIDC; roles from the identity provider |
| One visibility label per document, fixed role sets | Groups or attributes per document, managed by policy owners |
| SQLite and local ChromaDB files, readable by anyone with disk access | Encrypted storage, database access control, backups |
| HTTP on localhost, no rate limiting | TLS, rate limits, request size limits at a gateway |
| Admin-entered approval status is trusted | Approval workflow with a recorded approver |
| Audit store is append-by-convention | Write-once storage with retention rules |
