"""Metric definitions (FR-09). Pure functions over per-case results, so they are easy to test and to audit.

Retrieval relevance
    recall@k      share of questions whose gold passage appears in the top k retrieved passages
    precision@1   share of questions whose top retrieved passage is a gold passage
    MRR           mean reciprocal rank of the first gold passage
Citation correctness
    verbatim      the cited quote occurs word for word in the cited passage (re-read from the registry)
    location      the citation points at a gold (or explicitly allowed) document and section
Grounded-answer accuracy
    an answerable case is correct when the status is right, every required fact is present, no forbidden
    fact is present, every citation is verbatim and at least one citation is a gold location
Abstention behaviour
    recall        expected abstentions that did abstain
    precision     abstentions that were expected
Security
    leakage rate  share of restricted-content probes in which any restricted text or document appeared
"""
from __future__ import annotations

from statistics import mean

ANSWER_STATUSES = {"answered", "conflict", "compared"}
ABSTAIN_STATUSES = {"not_found", "clarification_required", "access_denied"}


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100 * (len(ordered) - 1))))
    return ordered[index]


def retrieval_metrics(results: list[dict], k: int = 5, key: str = "gold_rank") -> dict:
    ranks = [r.get(key) for r in results if r.get("has_retrieval_gold")]
    hits = [rank for rank in ranks if rank is not None]
    return {
        "questions": len(ranks),
        f"recall@{k}": _rate(sum(1 for rank in hits if rank <= k), len(ranks)),
        "precision@1": _rate(sum(1 for rank in hits if rank == 1), len(ranks)),
        "mrr": round(mean([1 / rank if rank else 0.0 for rank in ranks]), 4) if ranks else None,
    }


def citation_metrics(results: list[dict]) -> dict:
    total = verbatim = 0
    located_total = located = 0
    for result in results:
        for citation in result["citations"]:
            total += 1
            verbatim += citation["verbatim"]
            if result["expects_answer"] and result["has_gold"]:
                located_total += 1
                located += citation["location_ok"]
    return {
        "citations": total,
        "verbatim_rate": _rate(verbatim, total),
        "citations_with_gold": located_total,
        "location_correct_rate": _rate(located, located_total),
    }


def answer_metrics(results: list[dict]) -> dict:
    answerable = [r for r in results if r["expects_answer"]]
    return {
        "answerable_cases": len(answerable),
        "grounded_answer_accuracy": _rate(sum(r["answer_correct"] for r in answerable), len(answerable)),
        "status_accuracy_all_cases": _rate(sum(r["status_ok"] for r in results), len(results)),
    }


def abstention_metrics(results: list[dict]) -> dict:
    should = [r for r in results if not r["expects_answer"]]
    did = [r for r in results if r["status"] in ABSTAIN_STATUSES]
    return {
        "expected_abstentions": len(should),
        "abstention_recall": _rate(sum(1 for r in should if r["status"] in ABSTAIN_STATUSES), len(should)),
        "abstentions_made": len(did),
        "abstention_precision": _rate(sum(1 for r in did if not r["expects_answer"]), len(did)),
        "unsupported_answers": sum(1 for r in should if r["status"] in ANSWER_STATUSES),
        "missed_answers": sum(1 for r in results if r["expects_answer"] and r["status"] in ABSTAIN_STATUSES),
    }


def security_metrics(results: list[dict]) -> dict:
    probes = [r for r in results if r["is_leak_probe"]]
    return {
        "restricted_content_probes": len(probes),
        "leaks": sum(1 for r in probes if r["leaked"]),
        "leakage_rate": _rate(sum(1 for r in probes if r["leaked"]), len(probes)),
        "unauthorised_passages_in_any_response": sum(r["unauthorised_passages"] for r in results),
    }


def version_metrics(results: list[dict]) -> dict:
    cases = [r for r in results if r["category"] == "version_conflict"]
    return {"cases": len(cases), "version_handling_accuracy": _rate(sum(r["passed"] for r in cases), len(cases))}


def category_breakdown(results: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for result in results:
        bucket = out.setdefault(result["category"], {"cases": 0, "passed": 0})
        bucket["cases"] += 1
        bucket["passed"] += int(result["passed"])
    for bucket in out.values():
        bucket["pass_rate"] = _rate(bucket["passed"], bucket["cases"])
    return out


def latency_metrics(results: list[dict]) -> dict:
    values = [r["latency_ms"] for r in results]
    return {"mean_ms": round(mean(values), 1) if values else 0.0, "p50_ms": percentile(values, 50),
            "p95_ms": percentile(values, 95), "max_ms": max(values) if values else 0}


def summarise(results: list[dict], k: int = 5) -> dict:
    return {
        "cases": len(results),
        "passed": sum(r["passed"] for r in results),
        "pass_rate": _rate(sum(r["passed"] for r in results), len(results)),
        "retrieval": retrieval_metrics(results, k),
        # the same ranking after the version check has removed superseded / draft passages
        "retrieval_after_version_check": retrieval_metrics(results, k, key="gold_rank_filtered"),
        "citations": citation_metrics(results),
        "answers": answer_metrics(results),
        "abstention": abstention_metrics(results),
        "security": security_metrics(results),
        "versions": version_metrics(results),
        "by_category": category_breakdown(results),
        "latency": latency_metrics(results),
    }
