"""Unit tests for Verso's continuous evaluation benchmark harness."""
from pathlib import Path

from eval.benchmark import suite as B


def test_offline_benchmark_suite_runs_cleanly():
    report = B.run_offline_suite(Path("eval/benchmark/cases.yaml"))
    assert report["extraction"]["overall_exact_match"] == 1.0
    assert report["checks"]["outcome_accuracy"] == 1.0
    assert report["checks"]["finding_f1"] == 1.0
    assert report["qa"]["passed"] == report["qa"]["cases"] == 3


def test_qa_scorer_catches_hallucinated_citations_and_failed_abstention():
    case = {
        "id": "abstain-check",
        "expect_abstain": True,
        "must_include": ["Austrian"],
        "must_not_include": ["guaranteed"],
    }
    bad = B.score_qa_response(
        "All Austrian objects were returned [card:999999].",
        case,
        allowed_citations=["card:1"],
    )
    assert not bad["passed"]
    assert not bad["abstained"]
    assert bad["invalid_citations"] == ["card:999999"]
