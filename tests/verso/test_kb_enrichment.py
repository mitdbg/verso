"""Unit tests for Verso Knowledge Base enrichment parsers (Knoedler, Belgium, AGORHA)
and /api/atlas/provenance/kb-stats."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_demo_data import build_demo
from scripts.enrich_verso_kb import (
    parse_agorha_record,
    parse_belgium_html,
    parse_knoedler_row,
)
from services.verso import findings as PF
from services.verso.app import create_app


def test_parse_knoedler_row_strips_buyer_street_address() -> None:
    row = {
        "PI Record No.": "K-40452",
        "Stock Book No.": "4",
        "Knoedler Number": "4655a",
        "Artist Name 1": "Tamburini",
        "Title": "Never too late to mend",
        "Object Type": "Painting",
        "Entry Date-Year": "1884",
        "Sale Date-Year": "1885",
        "Sell Auth Name 1": "Tooth, (Arthur), and Sons",
        "Buy Auth Name 1": "Palmer, Lowell M.",
        "Buy Auth Addr 1": "206 Clinton Ave., Brooklyn, NY, USA",
        "Present Loc Inst": "National Gallery of Art",
        "Present Loc Acc": "1942.9.10",
        "Rosetta Handle": "http://hdl.handle.net/10020/2012m54_fl4155415",
    }
    rec = parse_knoedler_row(row)
    assert rec is not None
    assert rec["id"] == "knoedler:K-40452"
    assert rec["min_year"] == 1884
    assert rec["max_year"] == 1885
    serialized = json.dumps(rec["body"])
    assert "206 Clinton Ave." not in serialized
    assert "Palmer, Lowell M." in serialized
    assert any(n["kind"] == "inventory" and n["norm"] == "1942.9.10" for n in rec["numbers"])


def test_parse_belgium_html_extracts_err_code_and_disclaimer() -> None:
    sample = """<!DOCTYPE html><html><head>
    <meta name="description" content="MA-AN 24 a-f (E.R.R.)" />
    <link rel="canonical" href="https://lootedart.belgium.be/en/art/6-small-pendants" />
    </head><body><main>
      <h1>Roman school - 6 small pendants</h1>
      <div class="field__label">Artist</div><div class="field__item">Roman school</div>
      <div class="field__label">Dimension</div><div class="field__item">1,5 x 2,9 cm</div>
      <div class="field__label">Was in possession of</div><div class="field__item">Andriesse Hugo</div>
      <div class="field__label">Last known acquirer</div><div class="field__item">Einsatzstab Rosenberg</div>
    </main></body></html>"""
    rec = parse_belgium_html(sample, node_id="10000")
    assert rec is not None
    assert rec["id"] == "belgium:10000"
    assert rec["title"] == "6 small pendants"
    assert rec["body"]["images"] == []
    assert "researcher verification" in rec["body"]["kind_note"].lower()
    assert any(n["kind"] == "err" and n["norm"].startswith("MA-AN24") for n in rec["numbers"])


def test_parse_agorha_enforces_cc_by_4_and_strips_addresses() -> None:
    non_cc = {
        "id": "x1",
        "internal": {"uniqueKey": 1, "permalink": "https://agorha.inha.fr/ark:/1"},
        "content": {"recordManagementInformation": {"recordLicence": {"value": "All rights reserved"}}},
    }
    assert parse_agorha_record(non_cc, folder="db76_PERSON") is None

    cc_rec = {
        "id": "x2",
        "internal": {"uniqueKey": 5248, "permalink": "https://agorha.inha.fr/ark:/54721/test"},
        "content": {
            "recordManagementInformation": {"recordLicence": {"value": "Attribution 4.0 International (CC BY 4.0)"}},
            "identificationInformation": {"name": [{"firstname": {"value": "Arthur"}, "lastname": {"value": "Sambon"}}]},
            "addressInformation": {"address": [{"label": {"value": "7 square Messine, 75008 Paris"}}]},
            "mediaInformation": {"media": [{"url": "https://example.org/restricted.jpg"}]},
        },
    }
    rec = parse_agorha_record(cc_rec, folder="db76_PERSON")
    assert rec is not None
    assert rec["kind"] == "agorha_rama"
    assert rec["title"] == "Arthur Sambon"
    serialized = json.dumps(rec["body"])
    assert "7 square Messine" not in serialized
    assert "restricted.jpg" not in serialized
    assert "never an accusation" in rec["body"]["kind_note"].lower()


def test_kb_stats_endpoint(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    build_demo(data_dir)
    app = create_app(findings=PF.Settings(root=data_dir), provenance_chat=None)
    client = TestClient(app)
    r = client.get("/api/atlas/provenance/kb-stats")
    assert r.status_code == 200
    body = r.json()
    assert body["authorities_total"] >= 30
    assert "record_links_by_type" in body
