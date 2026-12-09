"""Unit tests for the direct Akmon -> verso_serve PostgreSQL projector."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.project_akmon_to_verso import project_node_to_verso_record, sanitize_attrs


def test_sanitize_attrs_strips_forbidden_and_redacts_phones() -> None:
    raw = {
        "title": "Portrait",
        "match_score": 0.98,
        "persecuted": True,
        "private_address": "123 Hidden St",
        "_internal": "secret",
        "reporter_verbatim": "Claimant tel +49 30 12345678 Berlin",
    }
    clean = sanitize_attrs(raw)
    assert "match_score" not in clean
    assert "persecuted" not in clean
    assert "private_address" not in clean
    assert "_internal" not in clean
    assert "[redacted]" in clean["reporter_verbatim"]
    assert "12345678" not in clean["reporter_verbatim"]


def test_project_property_card_with_lora_ocr_fields() -> None:
    rec = project_node_to_verso_record(
        "compliance:provenance:item:wartime_provenance:property_card:munich%3A4833:card%3A167412168:abc",
        "wprov_property_card",
        {
            "naid": "167412168",
            "entity": "munich:4833",
            "subject_verbatim": "Le Port de Trouville",
            "presumed_owner_ocr": "Rothschild, Alphonse",
            "history_ownership_ocr": "Confiscated Paris 1941; Alt Aussee",
            "ocr_adapter": "qwen25-dhm-stage2-gold",
        },
    )
    assert rec is not None
    assert rec["id"] == "card:167412168"
    assert rec["kind"] == "card"
    labels = {f["label"]: f["value"] for f in rec["body"]["fields"]}
    assert labels["Presumed owner (OCR)"] == "Rothschild, Alphonse"
    assert labels["History / ownership (OCR)"] == "Confiscated Paris 1941; Alt Aussee"
    assert labels["OCR adapter"] == "qwen25-dhm-stage2-gold"
    assert any(n["kind"] == "munich" and n["norm"] == "4833" for n in rec["numbers"])


def test_project_lead_subtypes_carry_epistemic_disclaimer() -> None:
    rec = project_node_to_verso_record(
        "compliance:provenance:item:ruling:uk-sap-1",
        "wprov_commission_ruling",
        {"case_id": "uk-sap-2001", "case_title": "Beneventan Missal", "body": "UK Spoliation Advisory Panel"},
    )
    assert rec is not None
    assert rec["id"] == "ruling:uk-sap-2001"
    assert rec["kind"] == "commission_ruling"
    assert "never an automated determination" in rec["body"]["kind_note"]
