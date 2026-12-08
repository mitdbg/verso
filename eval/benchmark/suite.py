"""Continuous provenance evaluation benchmark (extraction, checks, and grounded QA).

Three tiers:
1. ``score_extraction`` — per-field exact match and normalized character similarity for
   property-card readers (Tesseract, PaddleOCR, PaddleOCR-VL, or API VLMs).
2. ``score_checks`` — outcome accuracy and finding precision/recall for deterministic checks.
3. ``score_qa_response`` — grounded citation checks, required-fact recall, and explicit
   abstention scoring when sources are absent.

Run from repo root::

    uv run python -m eval.benchmark.suite --cases eval/benchmark/cases.yaml
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml

_CIT_RE = re.compile(r"\[([a-z][a-z0-9_]*:[^\]\s,;]+(?:\s*[;,]\s*[a-z][a-z0-9_]*:[^\]\s,;]+)*)\](?!\()")
_WS_RE = re.compile(r"\s+")
_ABSTAIN_RE = re.compile(
    r"\b(does not hold|not in the graph|no records?|missing|cannot answer|cannot determine|"
    r"not available|not covered|absent from|no data)\b",
    re.I,
)


def _norm(val: Any) -> str:
    if val is None:
        return ""
    return _WS_RE.sub(" ", str(val).strip().lower())


def score_extraction(
    predictions: Sequence[Mapping[str, Any]],
    gold: Sequence[Mapping[str, Any]],
    *,
    fields: Sequence[str] = ("card_number", "author", "subject", "measurements", "depot_possessor", "arrival_date", "exit"),
) -> dict[str, Any]:
    """Score extracted card fields against a gold set by exact match and normalized similarity."""
    pred_by_id = {str(p["card_id"]): (p.get("fields") or {}) for p in predictions}
    per_field: dict[str, dict[str, float]] = {}

    total_n = 0
    total_exact = 0
    total_sim = 0.0

    for fname in fields:
        n = 0
        exact = 0
        sim_sum = 0.0
        for g in gold:
            cid = str(g["card_id"])
            g_fields = g.get("fields") or {}
            if fname not in g_fields:
                continue
            g_val = _norm(g_fields[fname])
            raw_pred = pred_by_id.get(cid, {}).get(fname)
            if isinstance(raw_pred, Mapping):
                raw_pred = raw_pred.get("original")
            p_val = _norm(raw_pred)
            n += 1
            if p_val == g_val:
                exact += 1
                sim = 1.0
            else:
                sim = difflib.SequenceMatcher(None, g_val, p_val).ratio()
            sim_sum += sim
        if n:
            per_field[fname] = {
                "count": n,
                "exact_match": round(exact / n, 4),
                "mean_similarity": round(sim_sum / n, 4),
            }
            total_n += n
            total_exact += exact
            total_sim += sim_sum

    return {
        "cards_scored": len(gold),
        "fields_scored": total_n,
        "overall_exact_match": round(total_exact / total_n, 4) if total_n else 0.0,
        "overall_similarity": round(total_sim / total_n, 4) if total_n else 0.0,
        "per_field": per_field,
    }


def score_checks(
    predictions: Sequence[Mapping[str, Any]],
    gold: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Score check outcomes (`pass`, `finding`, `cannot_tell`) and finding precision/recall."""
    pred_map = {(str(p["check"]), str(p["subject"])): str(p["outcome"]) for p in predictions}
    tp = fp = fn = exact = 0
    for g in gold:
        key = (str(g["check"]), str(g["subject"]))
        expected = str(g["outcome"])
        got = pred_map.get(key)
        if got == expected:
            exact += 1
        if expected == "finding" and got == "finding":
            tp += 1
        elif expected != "finding" and got == "finding":
            fp += 1
        elif expected == "finding" and got != "finding":
            fn += 1

    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    total = len(gold)
    return {
        "cases": total,
        "outcome_accuracy": round(exact / total, 4) if total else 0.0,
        "finding_precision": round(precision, 4),
        "finding_recall": round(recall, 4),
        "finding_f1": round(f1, 4),
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }


def extract_citations(text: str) -> list[str]:
    found: list[str] = []
    for m in _CIT_RE.finditer(text or ""):
        for part in re.split(r"\s*[;,]\s*", m.group(1)):
            cid = part.strip().rstrip(".)")
            if cid and cid not in found:
                found.append(cid)
    return found


def score_qa_response(
    answer: str,
    case: Mapping[str, Any],
    *,
    allowed_citations: Optional[Iterable[str]] = None,
) -> dict[str, Any]:
    """Score one grounded provenance QA response against a benchmark case."""
    low = (answer or "").lower()
    must_include = [str(x) for x in (case.get("must_include") or ())]
    must_not_include = [str(x) for x in (case.get("must_not_include") or ())]
    expect_abstain = bool(case.get("expect_abstain", False))

    included_hits = [term for term in must_include if term.lower() in low]
    forbidden_hits = [term for term in must_not_include if term.lower() in low]
    abstained = bool(_ABSTAIN_RE.search(answer or ""))

    citations = extract_citations(answer or "")
    invalid_citations: list[str] = []
    if allowed_citations is not None:
        allowed = set(allowed_citations)
        invalid_citations = [c for c in citations if c not in allowed]

    fact_recall = (len(included_hits) / len(must_include)) if must_include else 1.0
    passed = (
        fact_recall == 1.0
        and not forbidden_hits
        and not invalid_citations
        and (not expect_abstain or abstained)
    )
    return {
        "id": str(case.get("id", "")),
        "passed": passed,
        "fact_recall": round(fact_recall, 4),
        "abstained": abstained,
        "expect_abstain": expect_abstain,
        "citations": len(citations),
        "invalid_citations": invalid_citations,
        "forbidden_hits": forbidden_hits,
    }


def run_offline_suite(cases_path: Path) -> dict[str, Any]:
    """Run the self-contained reference cases in ``cases.yaml`` and return a summary report."""
    spec = yaml.safe_load(cases_path.read_text(encoding="utf-8"))
    ext = spec.get("extraction") or {}
    chk = spec.get("checks") or {}
    qa = spec.get("qa") or []

    ext_score = score_extraction(ext.get("reference_predictions") or [], ext.get("gold") or [])
    chk_score = score_checks(chk.get("reference_predictions") or [], chk.get("gold") or [])
    qa_scores = [
        score_qa_response(
            str(case.get("reference_answer") or ""),
            case,
            allowed_citations=case.get("allowed_citations"),
        )
        for case in qa
    ]
    return {
        "suite": spec.get("suite", "verso-provenance-benchmark"),
        "version": spec.get("version", "1"),
        "extraction": ext_score,
        "checks": chk_score,
        "qa": {
            "cases": len(qa_scores),
            "passed": sum(1 for r in qa_scores if r["passed"]),
            "results": qa_scores,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Verso provenance evaluation benchmark.")
    parser.add_argument("--cases", type=Path, default=Path("eval/benchmark/cases.yaml"))
    args = parser.parse_args()
    report = run_offline_suite(args.cases)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
