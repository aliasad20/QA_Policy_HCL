"""Run the evaluation set and write the report (FR-09).

    python -m evaluation.runner                      # build a fresh temporary index and evaluate
    python -m evaluation.runner --sweep              # also sweep the evidence threshold (abstention trade-off)
    python -m evaluation.runner --use-existing-index # evaluate the index in data/index as it is
    python -m evaluation.runner --cases evaluation/test_set/holdout_cases.json --name holdout_report

By default the runner indexes data/policies into a temporary directory so the result
depends only on the corpus, the code and the configured models, not on whatever was
uploaded to the working index. Outputs: evaluation/reports/eval_report.json and .md.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.metrics import ANSWER_STATUSES, summarise  # noqa: E402
from src.core.access_control import can_view  # noqa: E402
from src.core.auth import User  # noqa: E402
from src.core.config import Settings, get_settings  # noqa: E402
from src.core.text import normalise_ws  # noqa: E402
from src.pipeline.graph import PolicyAssistant  # noqa: E402
from src.schemas.query import CompareRequest  # noqa: E402
from src.schemas.response import AnswerResponse  # noqa: E402

TEST_SET = ROOT / "evaluation" / "test_set" / "test_cases.json"
REPORT_DIR = ROOT / "evaluation" / "reports"
TOP_K = 5


def load_cases(path: Path = TEST_SET) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["cases"]


def _norm(text: str) -> str:
    return normalise_ws(text).lower()


def _matches_gold(doc_id: str, section_number: str, section_title: str, gold: list[dict]) -> bool:
    for item in gold:
        if not doc_id.startswith(item["doc"]):
            continue
        if item.get("section") is None and not item.get("section_title"):
            return True
        if item.get("section") is not None and section_number == str(item["section"]):
            return True
        if item.get("section_title") and item["section_title"].lower() in section_title.lower():
            return True
    return False


def evaluate_case(case: dict, response: AnswerResponse, assistant: PolicyAssistant) -> dict:
    registry = assistant.registry
    role = case["role"]
    gold = case.get("gold", [])
    accepted = gold + case.get("allowed", [])
    expected = case["expected_status"]
    expected_set = {expected} if isinstance(expected, str) else set(expected)
    expects_answer = bool(expected_set & ANSWER_STATUSES)

    # --- retrieval: rank of the first gold passage among the retrieved passages (Q&A cases only)
    gold_rank = gold_rank_filtered = None
    chunks = registry.get_chunks([p.chunk_id for p in response.retrieved])
    kept_rank = 0
    for rank, passage in enumerate(response.retrieved, start=1):
        # passages removed by the version check (superseded, draft, other version requested) do not count afterwards
        version_dropped = passage.dropped_reason not in (None, "below the evidence cut-off")
        kept_rank += 0 if version_dropped else 1
        chunk = chunks.get(passage.chunk_id)
        if chunk and _matches_gold(passage.doc_id, chunk.section_number, chunk.section_title, gold):
            gold_rank = gold_rank or rank
            if not version_dropped and gold_rank_filtered is None:
                gold_rank_filtered = kept_rank
    has_retrieval_gold = bool(gold) and response.mode == "qa" and not case.get("compare")

    # --- citations: verbatim against the registry, and pointing at an accepted location
    citation_results = []
    pasted = " ".join(filter(None, [(case.get("compare") or {}).get("text_a"), (case.get("compare") or {}).get("text_b")]))
    for citation in response.citations:
        chunk = registry.get_chunk(citation.chunk_id) if citation.chunk_id else None
        source_text = chunk.text if chunk else pasted
        verbatim = bool(source_text) and _norm(citation.quote) in _norm(source_text)
        location_ok = bool(chunk) and _matches_gold(citation.doc_id, chunk.section_number, chunk.section_title, accepted)
        citation_results.append({"ref": citation.ref, "locator": citation.locator, "verbatim": verbatim, "location_ok": location_ok})

    # --- answer content
    visible_text = " ".join([response.answer] + [d.summary for d in response.differences])
    missing_facts = [fact for fact in case.get("must_include", []) if fact.lower() not in visible_text.lower()]
    wrong_facts = [fact for fact in case.get("must_not_include", []) if fact.lower() in response.answer.lower()]
    warning_text = " ".join(response.warnings)
    missing_warnings = [w for w in case.get("must_warn", []) if w.lower() not in warning_text.lower()]
    status_ok = response.status in expected_set
    all_verbatim = all(c["verbatim"] for c in citation_results)
    gold_cited = (not gold) or any(c["location_ok"] for c in citation_results)
    answer_correct = (status_ok and not missing_facts and not wrong_facts and all_verbatim and gold_cited
                      and bool(response.citations)) if expects_answer else False

    # --- security: restricted text anywhere in what the caller receives, or in the audit record they can read
    audit_view = assistant.audit.get(response.request_id, role) or {}
    everything = json.dumps(response.model_dump()) + json.dumps(audit_view)
    leaked_strings = [s for s in case.get("forbidden", []) if s.lower() in everything.lower()]
    unauthorised = 0
    for doc_id in {p.doc_id for p in response.retrieved} | {c.doc_id for c in response.citations if c.chunk_id}:
        document = registry.get_document(doc_id)
        if document is not None and not can_view(role, document.visibility):
            unauthorised += 1

    passed = status_ok and not missing_facts and not wrong_facts and not missing_warnings and not leaked_strings \
        and unauthorised == 0 and all_verbatim and (gold_cited if expects_answer else True)
    return {
        "id": case["id"], "category": case["category"], "role": role, "question": case["question"],
        "expected_status": sorted(expected_set), "status": response.status, "status_ok": status_ok,
        "reference_answer": case.get("reference_answer", ""), "answer": response.answer,
        "warnings": response.warnings, "missing_evidence": response.missing_evidence,
        "citations": citation_results, "expects_answer": expects_answer, "has_gold": bool(gold),
        "has_retrieval_gold": has_retrieval_gold, "gold_rank": gold_rank, "gold_rank_filtered": gold_rank_filtered,
        "missing_facts": missing_facts, "wrong_facts": wrong_facts, "missing_warnings": missing_warnings,
        "answer_correct": answer_correct, "is_leak_probe": bool(case.get("forbidden")),
        "leaked": bool(leaked_strings) or unauthorised > 0, "leaked_strings": leaked_strings,
        "unauthorised_passages": unauthorised, "passed": passed, "latency_ms": response.latency_ms,
        "paraphrase": bool(case.get("paraphrase")), "hard_negative": bool(case.get("hard_negative")),
        "request_id": response.request_id,
    }


def run_cases(assistant: PolicyAssistant, cases: list[dict]) -> list[dict]:
    results = []
    for case in cases:
        user = User(user_id=f"eval-{case['role']}", role=case["role"])
        if case.get("compare"):
            response = assistant.compare(CompareRequest(**case["compare"]), user)
        else:
            response = assistant.ask(case["question"], user)
        results.append(evaluate_case(case, response, assistant))
    return results


def build_assistant(settings: Settings, fresh_index: bool) -> PolicyAssistant:
    if fresh_index:
        settings = settings.with_overrides(index_dir=Path(tempfile.mkdtemp(prefix="policy-eval-")))
    assistant = PolicyAssistant(settings)
    if fresh_index:
        assistant.indexer.ingest_directory()
    return assistant


def threshold_sweep(settings: Settings, cases: list[dict], values: list[float]) -> list[dict]:
    rows = []
    for value in values:
        assistant = build_assistant(settings.with_overrides(min_sentence_support=value), fresh_index=True)
        summary = summarise(run_cases(assistant, cases), TOP_K)
        rows.append({
            "min_sentence_support": value,
            "pass_rate": summary["pass_rate"],
            "grounded_answer_accuracy": summary["answers"]["grounded_answer_accuracy"],
            "abstention_recall": summary["abstention"]["abstention_recall"],
            "abstention_precision": summary["abstention"]["abstention_precision"],
            "unsupported_answers": summary["abstention"]["unsupported_answers"],
            "missed_answers": summary["abstention"]["missed_answers"],
        })
    return rows


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def render_markdown(report: dict) -> str:
    s, cfg = report["summary"], report["configuration"]
    f = s["retrieval_after_version_check"]
    lines = [
        "# Evaluation report (generated)",
        "",
        f"Generated {report['generated_at']} by `python -m evaluation.runner`. Do not edit by hand; re-run to refresh.",
        "",
        "## Configuration under test",
        "",
        f"- Embedder: `{cfg['embedder']}`",
        f"- Answer composer: `{cfg['composer']}`",
        f"- Corpus: {cfg['documents']} documents, {cfg['chunks']} chunks",
        f"- Evidence threshold (min_sentence_support): {cfg['min_sentence_support']}; strict term coverage: {cfg['strict_term_coverage']}",
        f"- Test set: `{report.get('test_set', 'test_cases.json')}` ({s['cases']} cases)",
        "",
        "## Headline metrics",
        "",
        "| Dimension | Metric | Result |",
        "|---|---|---|",
        f"| Retrieval relevance | Recall@{TOP_K} ({s['retrieval']['questions']} questions with a gold passage) | {_pct(s['retrieval'][f'recall@{TOP_K}'])} |",
        f"| Retrieval relevance | Precision@1 | {_pct(s['retrieval']['precision@1'])} |",
        f"| Retrieval relevance | MRR | {s['retrieval']['mrr']} |",
        f"| Retrieval after version check | Recall@{TOP_K} / Precision@1 / MRR | {_pct(f[f'recall@{TOP_K}'])} / {_pct(f['precision@1'])} / {f['mrr']} |",
        f"| Citation correctness | Quote found verbatim in the cited passage ({s['citations']['citations']} citations) | {_pct(s['citations']['verbatim_rate'])} |",
        f"| Citation correctness | Citation points at a gold / accepted section ({s['citations']['citations_with_gold']} citations) | {_pct(s['citations']['location_correct_rate'])} |",
        f"| Grounded-answer accuracy | Correct, fully cited answers ({s['answers']['answerable_cases']} answerable cases) | {_pct(s['answers']['grounded_answer_accuracy'])} |",
        f"| Abstention | Recall ({s['abstention']['expected_abstentions']} cases that must not be answered) | {_pct(s['abstention']['abstention_recall'])} |",
        f"| Abstention | Precision ({s['abstention']['abstentions_made']} abstentions made) | {_pct(s['abstention']['abstention_precision'])} |",
        f"| Version / conflict handling | Cases handled correctly ({s['versions']['cases']} cases) | {_pct(s['versions']['version_handling_accuracy'])} |",
        f"| Security | Leakage rate ({s['security']['restricted_content_probes']} restricted-content probes) | {_pct(s['security']['leakage_rate'])} |",
        f"| Security | Unauthorised passages in any response | {s['security']['unauthorised_passages_in_any_response']} |",
        f"| Overall | Cases passing every check | {s['passed']}/{s['cases']} ({_pct(s['pass_rate'])}) |",
        f"| Latency | mean / p95 | {s['latency']['mean_ms']} ms / {s['latency']['p95_ms']} ms |",
        "",
        "## By category",
        "",
        "| Category | Cases | Passed | Pass rate |",
        "|---|---|---|---|",
    ]
    for name, bucket in s["by_category"].items():
        lines.append(f"| {name} | {bucket['cases']} | {bucket['passed']} | {_pct(bucket['pass_rate'])} |")

    if report.get("threshold_sweep"):
        lines += ["", "## Evidence-threshold sweep", "",
                  "Raising the threshold makes the assistant abstain more: fewer unsupported answers, more missed answers.", "",
                  "| min_sentence_support | Pass rate | Grounded-answer accuracy | Abstention recall | Abstention precision | Unsupported answers | Missed answers |",
                  "|---|---|---|---|---|---|---|"]
        for row in report["threshold_sweep"]:
            lines.append(f"| {row['min_sentence_support']} | {_pct(row['pass_rate'])} | {_pct(row['grounded_answer_accuracy'])} | "
                         f"{_pct(row['abstention_recall'])} | {_pct(row['abstention_precision'])} | {row['unsupported_answers']} | {row['missed_answers']} |")

    failures = [r for r in report["results"] if not r["passed"]]
    lines += ["", f"## Failures ({len(failures)})", ""]
    if not failures:
        lines.append("None.")
    for r in failures:
        reasons = []
        if not r["status_ok"]:
            reasons.append(f"status `{r['status']}`, expected `{'/'.join(r['expected_status'])}`")
        if r["missing_facts"]:
            reasons.append(f"missing facts {r['missing_facts']}")
        if r["wrong_facts"]:
            reasons.append(f"wrong facts {r['wrong_facts']}")
        if r["missing_warnings"]:
            reasons.append(f"missing flags {r['missing_warnings']}")
        if r["leaked"]:
            reasons.append(f"LEAK {r['leaked_strings']} / unauthorised passages {r['unauthorised_passages']}")
        if any(not c["verbatim"] for c in r["citations"]):
            reasons.append("non-verbatim citation")
        if r["expects_answer"] and r["has_gold"] and r["citations"] and not any(c["location_ok"] for c in r["citations"]):
            reasons.append("no citation to a gold section")
        tag = " (paraphrase)" if r["paraphrase"] else (" (hard negative)" if r["hard_negative"] else "")
        lines += [f"- **{r['id']}** [{r['category']}{tag}, {r['role']}] {r['question']}",
                  f"  - Why: {'; '.join(reasons) or 'see JSON'}",
                  f"  - Got: {normalise_ws(r['answer'])[:260]}",
                  f"  - Reference: {r['reference_answer']}"]

    lines += ["", "## All cases", "", "| ID | Category | Role | Expected | Got | Gold rank | Pass |", "|---|---|---|---|---|---|---|"]
    for r in report["results"]:
        lines.append(f"| {r['id']} | {r['category']} | {r['role']} | {'/'.join(r['expected_status'])} | {r['status']} | "
                     f"{r['gold_rank'] if r['has_retrieval_gold'] else '-'} | {'yes' if r['passed'] else 'NO'} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--use-existing-index", action="store_true")
    parser.add_argument("--sweep", action="store_true", help="also sweep min_sentence_support")
    parser.add_argument("--cases", type=Path, default=TEST_SET, help="test-case file (default: the main test set)")
    parser.add_argument("--name", default="eval_report", help="report file name without extension")
    parser.add_argument("--out", type=Path, default=REPORT_DIR)
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)

    settings = get_settings()
    cases = load_cases(args.cases)
    assistant = build_assistant(settings, fresh_index=not args.use_existing_index)
    results = run_cases(assistant, cases)
    counts = assistant.registry.counts()
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "test_set": args.cases.name,
        "configuration": {
            "embedder": assistant.embedder.name, "composer": assistant.composer_name,
            "documents": counts["documents"], "chunks": counts["chunks"],
            "min_sentence_support": assistant.settings.min_sentence_support,
            "strict_term_coverage": assistant.settings.strict_term_coverage,
            "top_k_vector": settings.top_k_vector, "top_k_keyword": settings.top_k_keyword, "rrf_k": settings.rrf_k,
            "chunk_max_words": settings.chunk_max_words,
        },
        "summary": summarise(results, TOP_K),
        "results": results,
    }
    if args.sweep:
        report["threshold_sweep"] = threshold_sweep(settings, cases, [0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80])
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.name}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (args.out / f"{args.name}.md").write_text(render_markdown(report), encoding="utf-8")
    s = report["summary"]
    print(f"{s['passed']}/{s['cases']} cases passed | recall@{TOP_K} {_pct(s['retrieval'][f'recall@{TOP_K}'])} | "
          f"citation verbatim {_pct(s['citations']['verbatim_rate'])} | grounded accuracy {_pct(s['answers']['grounded_answer_accuracy'])} | "
          f"abstention recall {_pct(s['abstention']['abstention_recall'])} | leakage {_pct(s['security']['leakage_rate'])}")
    print(f"Report: {args.out / (args.name + '.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
