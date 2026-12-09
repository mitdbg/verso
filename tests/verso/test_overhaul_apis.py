"""Tests for Verso overhaul APIs: Linked Art / Markdown dossiers, OCR review queue,
cross-source researcher leads, and updated Ask schema prompt."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_demo_data import build_demo
from services.verso import dossier as DOS
from services.verso import findings as PF
from services.verso.app import create_app
from services.verso.chat.prompt import provenance_prompt


def _make_client(tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "data"
    notes_dir = tmp_path / "notes"
    notes_dir.mkdir(parents=True)
    build_demo(data_dir)
    app = create_app(
        findings=PF.Settings(root=data_dir),
        provenance_chat=None,
    )
    # Also test with VERSO_NOTES_DIR set via env for OCR review + shortlist
    import os
    old = os.environ.get("VERSO_NOTES_DIR")
    os.environ["VERSO_NOTES_DIR"] = str(notes_dir)
    try:
        app = create_app(findings=PF.Settings(root=data_dir), provenance_chat=None)
    finally:
        if old is None:
            os.environ.pop("VERSO_NOTES_DIR", None)
        else:
            os.environ["VERSO_NOTES_DIR"] = old
    return TestClient(app)


def test_dossier_linked_art_and_markdown_endpoints(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    cfg = client.get("/api/atlas/config").json()
    assert cfg["shortlist_enabled"] is True
    assert cfg["ocr_reviews_enabled"] is True

    listing = client.get("/api/atlas/provenance/works/filter?limit=5").json()
    work_id = listing["works"]["items"][0]["id"]

    # Linked Art JSON-LD
    res_ld = client.get(f"/api/atlas/provenance/works/work/{work_id}/dossier?format=jsonld")
    assert res_ld.status_code == 200
    assert "application/ld+json" in res_ld.headers["content-type"]
    payload = res_ld.json()
    assert payload["@context"] == DOS.LINKED_ART_CONTEXT
    assert payload["type"] == "HumanMadeObject"
    assert payload["verso_metadata"]["work_id"] == work_id
    assert any("researcher leads" in r["content"] for r in payload["referred_to_by"])

    # Markdown dossier
    res_md = client.get(f"/api/atlas/provenance/works/work/{work_id}/dossier?format=markdown")
    assert res_md.status_code == 200
    assert "text/markdown" in res_md.headers["content-type"]
    text = res_md.text
    assert "# Provenance Dossier:" in text
    assert work_id in text
    assert "Epistemic notice" in text


def test_candidate_leads_endpoint_returns_epistemic_leads(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    listing = client.get("/api/atlas/provenance/works/filter?limit=10").json()
    work_id = listing["works"]["items"][0]["id"]

    res = client.get(f"/api/atlas/provenance/works/work/{work_id}/leads")
    assert res.status_code == 200
    body = res.json()
    assert body["work_id"] == work_id
    assert "researcher lead" in body["disclaimer"].lower()
    assert isinstance(body["leads"], list)
    for lead in body["leads"]:
        assert lead["status"] == "researcher_lead"
        assert "score" not in lead  # never expose opaque numeric confidence scores
        assert isinstance(lead["reasons"], list) and lead["reasons"]


def test_ocr_review_save_read_and_jsonl_export(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    listing = client.get("/api/atlas/provenance/works/filter?limit=5").json()
    work_id = listing["works"]["items"][0]["id"]
    work = client.get(f"/api/atlas/provenance/works/work/{work_id}").json()
    rec_id = work["file"]["records"][0]["id"]

    # Initially empty
    r0 = client.get(f"/api/atlas/provenance/ocr-reviews?record_id={rec_id}")
    assert r0.status_code == 200
    assert r0.json() == {"enabled": True, "review": None}

    # CSRF origin check enforced
    bad = client.post(
        "/api/atlas/provenance/ocr-reviews",
        json={"record_id": rec_id, "status": "corrected", "fields": {"presumed_owner": "Rothschild"}},
        headers={"Origin": "https://evil.example", "Host": "testserver"},
    )
    assert bad.status_code == 403

    # Valid save
    ok = client.post(
        "/api/atlas/provenance/ocr-reviews",
        json={
            "record_id": rec_id,
            "status": "corrected",
            "fields": {"presumed_owner": "Rothschild, Alphonse", "depot_possessor": "Altaussee"},
            "note": "Verified against microfilm scan.",
            "adapter": "qwen25-vl-7b-lora",
        },
        headers={"Origin": "http://testserver", "Host": "testserver"},
    )
    assert ok.status_code == 200
    saved = ok.json()["review"]
    assert saved["record_id"] == rec_id
    assert saved["status"] == "corrected"
    assert saved["fields"]["presumed_owner"] == "Rothschild, Alphonse"

    # Read back single + list + export JSONL
    r1 = client.get(f"/api/atlas/provenance/ocr-reviews?record_id={rec_id}").json()
    assert r1["review"]["fields"]["depot_possessor"] == "Altaussee"

    r_list = client.get("/api/atlas/provenance/ocr-reviews").json()
    assert len(r_list["items"]) == 1

    exp = client.get("/api/atlas/provenance/ocr-reviews/export.jsonl")
    assert exp.status_code == 200
    lines = [json.loads(line) for line in exp.text.strip().splitlines()]
    assert len(lines) == 1
    assert lines[0]["record_id"] == rec_id


def test_ask_prompt_covers_expanded_verso_sources() -> None:
    prompt = provenance_prompt("gen:test", "")
    assert "wprov_commission_ruling" in prompt
    assert "wprov_lostart_report" in prompt
    assert "presumed_owner_ocr" in prompt
    assert "Heidelberg German Sales" in prompt
    assert "DHM Munich CCP" in prompt


def test_ocr_queue_endpoint_and_status_transitions(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    q_all = client.get("/api/atlas/provenance/ocr-queue?status=all")
    assert q_all.status_code == 200
    body = q_all.json()
    assert body["enabled"] is True
    assert "summary" in body
    assert isinstance(body["items"], list)

    if body["items"]:
        target_id = body["items"][0]["id"]
        save = client.post(
            "/api/atlas/provenance/ocr-reviews",
            json={"record_id": target_id, "status": "verified", "fields": {"artist": "Rembrandt"}, "note": "Clear"},
            headers={"Origin": "http://testserver", "Host": "testserver"},
        )
        assert save.status_code == 200

        q_ver = client.get("/api/atlas/provenance/ocr-queue?status=verified").json()
        assert any(it["id"] == target_id for it in q_ver["items"])
        assert q_ver["summary"]["verified"] >= 1


def test_extract_ruling_refs_and_default_filter_predicate() -> None:
    from scripts.load_verso_postgres import _extract_ruling_refs, _slug_holder
    from services.verso.pg_store import PgWorkFinder
    from services.verso import workfilter as WF

    refs = _extract_ruling_refs(
        "Transferred via Munich CCP Nr. 14231 and Linz 3164; also cited as MNR 755 and NK 1842."
    )
    kinds = {k for k, _lbl, _norm in refs}
    assert {"munich", "linz", "mnr", "nk"}.issubset(kinds)
    assert _slug_holder("National Gallery of Art") == "museum:national-gallery-of-art"

    assert PgWorkFinder._is_default_filter(WF.Filter(), None) is True
    assert PgWorkFinder._is_default_filter(WF.Filter(q="MNR"), None) is False
    assert PgWorkFinder._is_default_filter(WF.Filter(source=("card",)), None) is False
    assert PgWorkFinder._is_default_filter(WF.Filter(), (0.0, 40.0, 15.0, 55.0)) is False
