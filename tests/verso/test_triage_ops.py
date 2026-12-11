"""Tests for user-tied Triage routes, ops/metrics telemetry, and Q5/visual backfill scripts."""
from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from services.verso import app as APP


def test_ops_metrics_and_triage_activity_anonymous(tmp_path: Path):
    client = TestClient(APP.create_app(findings=None, pg_dsn=""))
    r = client.get("/api/atlas/provenance/ops/metrics")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "http" in body
    assert body["http"]["requests_total"] >= 0

    r2 = client.get("/api/atlas/provenance/triage/my-activity")
    assert r2.status_code == 200
    act = r2.json()
    assert act["signed_in"] is False
    assert act["counts"]["total"] == 0
    assert act["recent"] == []


def test_match_queue_and_finding_review_require_pg_when_unconfigured():
    client = TestClient(APP.create_app(findings=None, pg_dsn=""))
    mq = client.get("/api/atlas/provenance/match-queue?kind=visual_candidate&pair=cross_museum")
    assert mq.status_code == 200
    data = mq.json()
    assert data["enabled"] is False
    assert "counts_by_pair" in data

    resp = client.post(
        "/api/atlas/provenance/findings/test-finding/review",
        json={"decision": "confirmed", "note": "checked"},
        headers={"origin": "http://testserver", "sec-fetch-site": "same-origin"},
    )
    assert resp.status_code == 503


def test_ext_image_proxy_enforces_strict_allowlist():
    client = TestClient(APP.create_app(findings=None, pg_dsn=""))
    for bad in ("http://127.0.0.1:4176/secret", "https://evil.example.com/a.jpg", "file:///etc/passwd"):
        r = client.get("/api/atlas/provenance/ext-image", params={"url": bad})
        assert r.status_code == 400
