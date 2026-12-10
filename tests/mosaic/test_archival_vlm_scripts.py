"""Unit tests for the multi-family archival VLM fine-tuning harness and DHM weak-label pairer."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "deployment" / "mosaic" / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_finetune_archival_vlm_prompts_and_lora_regex():
    mod = _load("finetune_archival_vlm")
    for fam, side in (
        ("munich_ccp", "front"),
        ("munich_ccp", "back"),
        ("wiesbaden_marburg", "front"),
        ("err_card", "front"),
        ("heidelberg_sale", "page"),
    ):
        p = mod.prompt_for(fam, side)
        assert "JSON" in p

    rx = re.compile(mod.detect_frozen_vision_lora_regex(object()))
    # Matches PaddleOCR-VL LLM & projector layers, and Qwen2.5-VL/Qwen3-VL LLM layers
    assert rx.search("model.layers.12.self_attn.q_proj")
    assert rx.search("model.language_model.layers.5.mlp.gate_proj")
    assert rx.search("mlp_AR.linear_1")
    # Does NOT match frozen vision encoder projections
    assert not rx.search("visual.vision_model.encoder.layers.0.self_attn.q_proj")
    assert not rx.search("visual.blocks.3.attn.qkv")


def test_harvest_dhm_weak_ocr_pairs_excludes_gold_and_ambiguous_shipments():
    mod = _load("harvest_dhm_ccp")
    dhm_records = [
        {"munich_no": "9435", "artist_verbatim": "Gab. v. Max", "title_verbatim": "Vision"},
        {"munich_no": "2399", "artist_verbatim": "Multiple", "title_verbatim": "Shipment"},
        {"munich_no": "1001", "artist_verbatim": "Rembrandt", "title_verbatim": "Portrait"},
    ]
    nara_by_munich = {
        "9435": [{"naid": 167637966, "series": "munich_linz", "images": [{"url": "u0"}, {"url": "u1"}]}],
        "2399": [
            {"naid": 111, "series": "munich_accessions", "images": [{"url": "a"}]},
            {"naid": 222, "series": "munich_accessions", "images": [{"url": "b"}]},
        ],
        "1001": [{"naid": 999999, "series": "munich_accessions", "images": [{"url": "x0"}, {"url": "x1"}]}],
    }
    gold_naids = {167637966}
    pairs = mod.build_weak_ocr_pairs(dhm_records, nara_by_munich, gold_naids)
    # 9435 excluded (gold), 2399 excluded (multi-object shipment), 1001 kept!
    assert len(pairs) == 1
    assert pairs[0]["naid"] == 999999
    assert pairs[0]["dhm_fields"]["author"] == "Rembrandt"
    assert pairs[0]["front_url"] == "x0"
    assert pairs[0]["back_url"] == "x1"


def test_prepare_archival_datasets_partitions_families_cleanly(tmp_path: Path):
    import json

    mod = _load("prepare_archival_datasets")
    cards = [
        {"naid": 1001, "series": "wiesbaden_accessions", "roll": 1, "subject_verbatim": "Landscape",
         "images": [{"url": "https://ex/1_0.jpg"}, {"url": "https://ex/1_1.jpg"}]},
        {"naid": 1002, "series": "marburg_1", "roll": 2, "subject_verbatim": "Portrait",
         "images": [{"url": "https://ex/2_0.jpg"}]},
        {"naid": 2001, "series": "err_cards", "roll": 3, "title": "Rothschild R-412",
         "associated_name_verbatim": "Rothschild",
         "images": [{"url": "https://ex/e_0.jpg", "extracted_text": "ERR R-412 Jeu de Paume Paris"}]},
        {"naid": 3001, "series": "munich_photos", "roll": 4, "title": "Photo 9435",
         "images": [{"url": "https://ex/p_0.jpg"}]},
    ]
    cards_p = tmp_path / "cards.jsonl"
    cards_p.write_text("".join(json.dumps(c) + "\n" for c in cards), encoding="utf-8")
    summary = mod.build_family_manifests(cards_p, tmp_path / "out", sample_per_family=10, download_images=False)
    assert summary["wiesbaden_marburg_sampled"] == 2
    assert summary["err_card_sampled"] == 1
    assert summary["munich_photos_sampled"] == 1
    err_row = json.loads((tmp_path / "out" / "err_card" / "err_card_manifest.jsonl").read_text().splitlines()[0])
    assert err_row["target"]["err_code"] == "R-412"
    assert err_row["target"]["intake_place"] == "Jeu de Paume"
