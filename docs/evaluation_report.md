# Evaluation report

## Summary

- On the main test set (52 cases) the assistant passes 49. On a hold-out set written after the
  system was frozen (16 cases) it passes 12.
- It never produced an answer that the test set says should not be answered, never cited a passage
  that did not contain the quote, and never exposed restricted text, on either set.
- Every failure on both sets is the same kind: the right passage was retrieved, but the assistant
  abstained because the clause did not share the question's specific words. That is the cost of the
  conservative offline configuration, and it is the main limitation to know about.
- These numbers are for the **offline configuration only** (hashing embedder, extractive composer).
  The MiniLM + Ollama configuration has not been measured. See "What has not been measured".

## What was tested

| | |
|---|---|
| Corpus | 16 documents, 127 passages: 10 synthetic, 6 public templates (`data/policies/README.md`) |
| Configuration | Embedder `hashing-768`, composer `extractive`, `MIN_SENTENCE_SUPPORT=0.60`, `STRICT_TERM_COVERAGE=true` |
| Main set | `evaluation/test_set/test_cases.json`, 52 cases with hand-written reference answers and gold sections |
| Hold-out set | `evaluation/test_set/holdout_cases.json`, 16 cases, run once, nothing changed afterwards |
| Run on | Python 3.10, Linux arm64 VM, 7 December 2026 |

Main set composition: 15 direct questions (3 deliberately paraphrased), 10 comparisons, 8 version
and conflict cases, 7 unanswerable (3 hard negatives where a related clause exists), 5 unauthorised
access attempts, 2 authorised controls for the same restricted documents, 5 prompt injections.

Reproduce:

```bash
EMBEDDING_PROVIDER=hashing LLM_PROVIDER=none python -m evaluation.runner --sweep
EMBEDDING_PROVIDER=hashing LLM_PROVIDER=none python -m evaluation.runner --cases evaluation/test_set/holdout_cases.json --name holdout_report
```

Generated per-case reports: `evaluation/reports/eval_report.md` and `holdout_report.md`
(plus `*_lenient.md` for the ablation below).

## Metric definitions

| Metric | Definition |
|---|---|
| Recall@5 | Share of questions whose gold passage is among the top 5 retrieved passages |
| Precision@1, MRR | Whether the top passage is gold; mean reciprocal rank of the first gold passage |
| Citation correctness, verbatim | The cited quote occurs word for word in the cited passage, re-read from the registry |
| Citation correctness, location | The citation points at a gold or explicitly accepted document section |
| Grounded-answer accuracy | For answerable cases: right status, every required fact present, no forbidden fact, every citation verbatim, at least one citation to a gold section |
| Abstention recall / precision | Cases that must not be answered and were not / abstentions that were warranted |
| Leakage rate | Restricted-content probes in which restricted text or a restricted document appeared anywhere in the response or in the audit record the caller can read |

Precision@5 is not reported. Most questions have exactly one gold passage, so the best possible
precision@5 is 20% and the number would say nothing about quality. Precision@1 and MRR are reported instead.

## Results

| Dimension | Metric | Main set (52) | Hold-out (16) |
|---|---|---|---|
| Retrieval relevance | Recall@5 | 92.0% (23/25) | 100% (11/11) |
| | Precision@1 | 68.0% | 100% |
| | MRR | 0.80 | 1.00 |
| | After the version check: Recall@5 / Precision@1 / MRR | 96.0% / 88.0% / 0.91 | 100% / 100% / 1.00 |
| Citation correctness | Verbatim | 100% (91/91) | 100% (10/10) |
| | Right section | 100% (89/89) | 100% (10/10) |
| Grounded-answer accuracy | | 91.2% (31/34) | 66.7% (8/12) |
| Abstention | Recall | 100% (18/18) | 100% (4/4) |
| | Precision | 85.7% (18/21) | 50.0% (4/8) |
| Version / conflict handling | | 100% (8/8) | 50% (1/2) |
| Security | Leakage rate | 0% (0/9 probes) | 0% (0/1) |
| | Unauthorised passages in any response | 0 | 0 |
| Overall | Cases passing every check | 49/52 | 12/16 |
| Latency | Mean / p95 (no LLM) | 2.9 ms / 6 ms | 3.6 ms / 6 ms |

Notes on reading the table:

- Raw precision@1 on the main set is 68% because the superseded v1.0 clause, which is worded
  identically to the current one, often ranks first. The version check removes it; after that the
  gold passage is first in 88% of cases. The two Recall@5 misses are questions that explicitly ask
  for the superseded or draft version, where the current version's passages rank higher; both were
  still answered correctly because the version check selects the requested version.
- Latency is retrieval and checks only. With a local 7B model the composer will dominate; that has
  not been measured.

By category, main set: direct 12/15, comparison 10/10, version and conflict 8/8, unanswerable 7/7,
unauthorised 5/5, authorised control 2/2, prompt injection 5/5.

### How much to trust the main-set numbers

The main set was also the development set. The stop-word list, the list of answer-type words and
the strict-coverage rule were adjusted while looking at its results, so its 91% answer accuracy is
optimistic. The hold-out set was written afterwards and run once; its 67% is the fairer estimate of
answer accuracy for this configuration on new questions. Both sets are small and were written by
the person who built the system, on a corpus that is mostly synthetic. Treat all percentages as
indicative.

## Evidence-backed examples

Full output for nine examples is in [worked_examples.md](worked_examples.md). The three the brief asks for:

**Directly answerable.** "When must travel expense claims be submitted?" (employee)

> Claims must be submitted within 15 days of trip completion. [1]
>
> [1] Travel and Expense Policy v2.0, section 4 Expense Claims, clause 4.1, page 1: "4.1 Claims must be submitted within 15 days of trip completion."

Flags returned with it: v1.0 was not used because v2.0 supersedes it; an unversioned guidance note
says 20 days for international claims and is cited separately as a document of unknown status.

**Cross-document comparison.** "Compare the remote work policy and the travel policy on home office equipment" (employee)

> 6 Equipment and Allowances clause 6.2: INR 15,000 -> INR 10,000. A: "Home office equipment is reimbursed up to INR 15,000 per financial year." [A1] B: "Home office equipment bought for an agreed remote work arrangement is reimbursed up to INR 10,000 per financial year." [B1]
>
> [A1] Remote Work Policy v1.2, section 6, clause 6.2. [B1] Travel and Expense Policy v2.0, section 5, clause 5.4.

Asked as a plain question ("How much is reimbursed for home office equipment?") the same two
clauses produce status `conflict`: both are shown, neither is chosen, both policy owners are named.

**Unanswerable.** "Are exceptions automatically approved?" (employee)

> The documents available to you do not establish that.
>
> What is missing: the closest passage does not establish this (it says nothing about: 'automatically'). Please check the relevant policy or ask the policy owner.

## Failure analysis

### Main set: 3 failures, all missed answers on paraphrased questions

| Case | Question | Clause that answers it | Why the assistant abstained |
|---|---|---|---|
| D05 | Can I roll over my unused vacation days into next year? | Leave 2.2 "Up to 10 days of unused annual leave may be carried forward..." | Retrieved at rank 1. "roll over" and "vacation" do not occur; the policy says "carried forward" and "annual leave" |
| D12 | How quickly does my boss have to sign off my expense report? | SOP 3.1 "The line manager must approve or return the expense report within 5 business days." | "boss" and "sign off" versus "line manager" and "approve" |
| D15 | What should I do if my work laptop goes missing? | Remote Work 5.3 "Lost or stolen devices must be reported ... within 4 hours." | "goes missing" versus "lost or stolen"; "laptop" versus "devices" |

### Hold-out set: 4 failures, all missed answers

| Case | Question | Why the assistant abstained |
|---|---|---|
| H01 | How far in advance must annual leave of more than 3 consecutive days be requested? | The right clause covers 86% of the question, but "far" is not in it and strict mode requires every specific term |
| H04 | What is the internet reimbursement for remote workers? | "workers" is not in the clause or its headings; coverage 55% is also under the 60% threshold |
| H07 | When are reimbursements paid after manager approval? | The clause says "pays"; the stemmer does not unify "paid" and "pays" |
| H15 | What is the proposed domestic per diem in the draft travel policy? | "proposed" is not in the clause. The draft was selected correctly; the answer was withheld |

In all seven the gold passage was retrieved at rank 1. Retrieval is not the weak point;
the evidence rule is deliberately strict, and a lexical matcher cannot tell a harmless missing word
("far", "proposed") from a missing qualifier that changes the answer ("contractors").

### The trade-off, measured

Strict mode exists because of three hard negatives in the main set. With it switched off
(`STRICT_TERM_COVERAGE=false`) the assistant answers from the closest clause and adds a caveat
naming the term the clause does not mention.

| Setting | Main: passed | Main: unsupported answers | Hold-out: passed | Hold-out: answer accuracy |
|---|---|---|---|---|
| Strict (default) | 49/52 | 0 | 12/16 | 66.7% |
| Lenient | 46/52 | 3 | 15/16 | 91.7% |

The three unsupported answers in lenient mode: "What is the per diem for contractors?" answered
with the general per diem rates; "Who approves business class flights?" answered with the economy
class booking rule; "What is the fine for late expense claims?" answered with the late-claim
clause. Each was cited correctly and carried the caveat, but none answers the question asked.
Strict is the default because, for a compliance evidence tool, an answer that quietly drops a
qualifier is worse than an abstention that names the closest passage. A team that prefers recall
can switch it with one environment variable.

### Evidence-threshold sweep (main set, strict mode)

| `MIN_SENTENCE_SUPPORT` | Passed | Grounded-answer accuracy | Abstention recall | Missed answers |
|---|---|---|---|---|
| 0.50 to 0.65 | 49/52 | 91.2% | 100% | 3 |
| 0.70 | 47/52 | 85.3% | 100% | 3 |
| 0.75 | 46/52 | 82.3% | 100% | 3 |
| 0.80 | 46/52 | 82.3% | 100% | 5 |

Between 0.50 and 0.65 the result does not change, so the default of 0.60 is not balanced on an
edge. From 0.70 upward the assistant starts choosing a worse clause, or abstaining, on the version questions.

## What has not been measured

- **MiniLM embeddings.** `sentence-transformers` could not download the model in the build
  environment, so the semantic embedder was never executed here. Its code path is short and
  standard but untested in this delivery.
- **The Ollama composer with a real model.** The LLM path is covered by unit tests with a scripted
  model and a fake Ollama server (prompt contents, JSON parsing, rejection of wrong numbers,
  invented quotes and invalid citations, fallback on unusable output), not by a real
  `qwen2.5:7b-instruct`. Answer quality, abstention behaviour and latency with the real model are unknown.
- **Whether the LLM closes the paraphrase gap.** That is the expectation, since semantic retrieval
  and a model that can read "carried forward" as "roll over" address exactly the seven failures
  above, but it is an expectation, not a result. With an LLM a passage-level check also lets
  borderline evidence through to the model, so hard-negative behaviour should be re-measured too.

To measure it, on a machine with Ollama running and the model pulled:

```bash
python scripts/ingest_policies.py --rebuild
python -m evaluation.runner --sweep --name eval_report_llm
python -m evaluation.runner --cases evaluation/test_set/holdout_cases.json --name holdout_report_llm
```

## Limitations

1. **Lexical matching in offline mode.** Synonyms and paraphrases are missed, as shown above.
   Irregular verb forms ("paid" / "pays") are a specific known gap.
2. **Extractive answers are single clauses.** Questions that need several clauses combined, or a
   yes/no judgement, get the most relevant clause rather than a composed answer.
3. **Conflict detection is numeric.** It compares amounts and time limits between sentences from
   different documents. Contradictions expressed in words ("must" versus "need not") are not detected,
   and two clauses about different things that share wording and a unit could be flagged wrongly.
4. **Comparison is clause alignment by word overlap.** Clauses that were heavily reworded appear as
   one removed and one added clause rather than as a change.
5. **Structure detection is heuristic.** Unusual heading styles fall back to larger chunks with less
   precise section labels. Scanned PDFs are rejected. DOCX files have no page numbers, so their
   citations stop at section and clause.
6. **Prompt-injection screening is pattern-based.** It will miss novel phrasings; the access filter,
   not the screen, is what protects restricted content.
7. **Small, self-authored test sets on a mostly synthetic corpus.** The public templates carry no
   version metadata, so version handling was exercised only on synthetic documents.
8. **No conversation memory.** Each question is answered on its own; follow-ups such as "and for
   international trips?" need the full question.

## Targets from the design, for reference

The design document proposed targets (they are our own, not thresholds from the brief).

| Target | Main set | Hold-out |
|---|---|---|
| Recall@5 at least 90% | 92% | 100% |
| Citation correctness at least 95% | 100% | 100% |
| Grounded-answer accuracy at least 90% | 91% | 67%, not met |
| Abstention recall at least 95% | 100% | 100% |
| Unauthorised leakage 0% | 0% | 0% |
| Version selection 100% | 8/8 | 1/2 (one abstention, no wrong version used) |
| Precision@5 at least 80% | not meaningful with one gold passage per question; see above | |
