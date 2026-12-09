"""Unit tests for Verso's Akmon-native ontology and open KB source adapters."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from provenance_sources.open_kb_sources import (
    AgorhaSource,
    BelgiumLootedSource,
    KnoedlerSource,
    ReferenceKbSource,
    parse_agorha_record,
    parse_belgium_html,
    parse_knoedler_row,
)

ROOT = Path(__file__).resolve().parents[1]


def test_akmon_deployment_lint_zero_blockers() -> None:
    okg_bin = str(Path(sys.executable).parent / "okg")
    proc = subprocess.run(
        [okg_bin, "deployment", "lint", str(ROOT), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(proc.stdout)
    blockers = [f for f in report["findings"] if f["severity"] == "blocker"]
    assert report["ok"] is True, f"Akmon lint failed with blockers: {blockers}"
    assert blockers == []


def test_knoedler_adapter_emits_akmon_nodefact_and_strips_address(tmp_path: Path) -> None:
    csv_dir = tmp_path / "getty_knoedler"
    csv_dir.mkdir()
    (csv_dir / "knoedler.csv").write_text(
        "PI Record No.,Title,Artist Name 1,Buyer Name 1,Buy Auth Addr 1\n"
        "K-42,Seascape,Boudin,Henry Clay Frick,1 East 70th Street Private\n",
        encoding="utf-8",
    )
    src = KnoedlerSource(deployment="provenance", raw_root=tmp_path)
    run = src.run("test-run")
    facts = list(run.facts)
    assert len(facts) == 1
    nf = facts[0]
    assert nf.subtype == "provenance_record"
    assert nf.node_id == "provrec:knoedler:K-42"
    assert "70th Street" not in nf.attrs["body_json"]
    assert "Henry Clay Frick" in nf.attrs["body_json"]


def test_agorha_adapter_cc_by_gate_and_canonical_name(tmp_path: Path) -> None:
    exp_dir = tmp_path / "agorha_market" / "exports" / "db76_PERSON"
    exp_dir.mkdir(parents=True)
    payload = [
        {
            "id": "ok-1",
            "internal": {"uniqueKey": 700, "permalink": "https://agorha.inha.fr/ark:/54721/ok-1"},
            "content": {
                "recordManagementInformation": {"recordSource": {"value": "licence : Attribution 4.0 International (CC BY 4.0)"}},
                "computedFacetPerson": ["/personne/Rochlitz, Gustav"],
                "addressInformation": {"address": [{"label": {"value": "12 rue Privée"}}]},
                "personLinkInformation": {
                    "personLink": [{"person": {"conceptPath": "/personne/Lohse, Bruno", "value": "Lohse, Bruno"}}]
                },
            },
        },
        {
            "id": "blocked-1",
            "internal": {"uniqueKey": 701},
            "content": {
                "recordManagementInformation": {"recordSource": {"value": "Tous droits réservés"}},
                "computedFacetPerson": ["/personne/Restricted, Name"],
            },
        },
    ]
    (exp_dir / "p001.json").write_text(json.dumps(payload), encoding="utf-8")
    src = AgorhaSource(deployment="provenance", raw_root=tmp_path)
    facts = list(src.run("test-run").facts)
    assert len(facts) == 1
    nf = facts[0]
    assert nf.attrs["title"] == "Rochlitz, Gustav"
    assert "Lohse, Bruno" in nf.attrs["body_json"]
    assert "12 rue Privée" not in nf.attrs["body_json"]


def test_belgium_adapter_metadata_only(tmp_path: Path) -> None:
    wdir = tmp_path / "belgium_lootedart" / "work"
    wdir.mkdir(parents=True)
    (wdir / "9001.html").write_text(
        '<html><head><meta name="description" content="MA-AN 24 (E.R.R.)"></head>'
        '<body><main><h1>Still Life</h1>'
        '<div class="field__label">Was in possession of</div><div class="field__item">Andriesse Hugo</div>'
        '</main></body></html>',
        encoding="utf-8",
    )
    src = BelgiumLootedSource(deployment="provenance", raw_root=tmp_path)
    facts = list(src.run("test-run").facts)
    assert len(facts) == 1
    assert facts[0].node_id == "provrec:belgium:9001"
    assert "MA-AN24" in facts[0].attrs["numbers_json"]


def test_reference_kb_source_emits_authorities_and_legal_edges() -> None:
    src = ReferenceKbSource(deployment="provenance", reference_dir=ROOT / "reference")
    facts = list(src.run("test-run").facts)
    subtypes = {getattr(f, "subtype", None) for f in facts}
    edge_types = {getattr(f, "edge_type", None) for f in facts}
    assert {"authority_entity", "legal_framework", "legal_passage"} <= subtypes
    assert "passage_of_framework" in edge_types
