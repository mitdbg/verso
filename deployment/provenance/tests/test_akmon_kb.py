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


def test_open_museum_parsers_enforce_rights_and_ulan() -> None:
    from provenance_sources.open_museum_adapters import (
        parse_aic_item,
        parse_cleveland_item,
        parse_met_row,
        parse_smk_item,
    )

    rec, ulans = parse_met_row({
        "Object ID": "436105",
        "Object Number": "29.100.12",
        "Title": "Still Life with Apples",
        "Artist Display Name": "Paul Cézanne",
        "Artist ULAN URL": "http://vocab.getty.edu/page/ulan/500004793",
        "Object Wikidata URL": "https://www.wikidata.org/wiki/Q19911675",
        "Classification": "Paintings",
    })
    assert ulans == [("500004793", "Paul Cézanne")]
    assert rec is not None and rec["id"] == "met_open:436105"

    aic = parse_aic_item({
        "id": 123,
        "title": "Water Lilies",
        "artist_title": "Claude Monet",
        "provenance_text": "Durand-Ruel, Paris, 1906.",
        "description": "CC BY 4.0 long narrative that must be omitted",
        "is_public_domain": True,
        "image_id": "abc-123",
    })
    assert aic is not None
    assert "CC BY 4.0 long narrative" not in json.dumps(aic)
    assert len(aic["images"]) == 1
    assert aic["images"][0]["url"] == "https://www.artic.edu/iiif/2/abc-123/full/600,/0/default.jpg"

    aic_non_pd = parse_aic_item({
        "id": 124,
        "title": "Modern Work",
        "provenance_text": "Purchased 1990.",
        "is_public_domain": False,
        "image_id": "restricted-999",
    })
    assert aic_non_pd is not None and aic_non_pd["images"] == []

    assert parse_smk_item({"id": "1", "public_domain": False, "object_history_note": "Held 1940"}) is None
    smk = parse_smk_item({
        "object_number": "KMS1",
        "public_domain": True,
        "object_history_note": "Acquired 1950",
        "titles": [{"title": "Harbor"}],
        "image_thumbnail": "https://iip-thumb.smk.dk/iiif/jp2/kms1.tif.jp2/full/!1024,/0/default.jpg",
    })
    assert smk is not None and smk["id"] == "smk_open:KMS1"
    assert len(smk["images"]) == 1 and smk["images"][0]["url"].startswith("https://iip-thumb.smk.dk/")

    cma = parse_cleveland_item({
        "id": "99",
        "title": "Portrait",
        "share_license_status": "CC0",
        "images": {"web": {"url": "https://openaccess-cdn.clevelandart.org/99_web.jpg"}},
        "provenance": [{"description": "Galerie Matthiesen", "dates": "1938"}],
    })
    assert cma is not None and cma["id"] == "cma_open:99"
    assert len(cma["images"]) == 1 and cma["images"][0]["url"] == "https://openaccess-cdn.clevelandart.org/99_web.jpg"


def test_vlm_ocr_merge_preserves_existing_fields_and_adds_attributed_ocr():
    from akmon_vlm_ocr_ingest import load_vlm_jsonl_records, merge_ocr_into_card_attrs

    existing = {
        "record_id": "card:167356501",
        "kind": "card",
        "kind_label": "National Archives card",
        "title": "5 marble bases",
        "artist": "",
        "picture_file": "abc.jpg",
        "has_image": "true",
        "body_json": json.dumps({
            "id": "card:167356501",
            "fields": [{"label": "Depot", "value": "Hohenfurth"}],
            "source": {"name": "NARA RG 260", "ref": "167356501"},
        }),
    }
    vlm = {
        "naid": "167356501",
        "family": "munich_ccp",
        "model": "Qwen/Qwen2.5-VL-7B-Instruct",
        "adapter": "qwen25_vl_7b_lora",
        "lora_fields": {
            "author": "Jan Weenix",
            "presumed_owner": "Austria A.Rothschild Coll.Vienna",
            "history_ownership": "Confiscated 1938",
            "card_number": "269/Hohenfurth/1",
        },
    }
    merged = merge_ocr_into_card_attrs("167356501", existing, vlm)
    assert merged["artist"] == "Jan Weenix"
    assert merged["ocr_adapter"] == "qwen25_vl_7b_lora"
    assert "A.Rothschild" in merged["text"]
    assert merged["picture_file"] == "abc.jpg"
    body = json.loads(merged["body_json"])
    labels = [f["label"] for f in body["fields"]]
    assert "Depot" in labels
    assert "OCR adapter" in labels
    assert "Presumed owner (OCR)" in labels
    assert "History / ownership (OCR)" in labels
