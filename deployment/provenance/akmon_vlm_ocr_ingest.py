#!/usr/bin/env python3
"""Ingest fine-tuned VLM LoRA archival property card extractions into Akmon Chronos.

Reads bulk Qwen2.5-VL-7B LoRA JSONL outputs (Munich CCP restitutions/transfers/Linz
and Wiesbaden/Marburg accession cards), deduplicates by NARA ``naid``, merges
clearly attributed ``* (OCR)`` fields onto existing ``provrec:card:<naid>`` nodes
without overwriting human transcriptions or existing archival fields, stamps
BM25-searchable ``attrs.text``, writes to Akmon Chronos via
``ChronosGraphStore.apply_facts``, and optionally publishes a new immutable Akmon
generation with materialized effective-attribute overlay markers.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

import psycopg
from okg.substrate.graph_store import ChronosGraphStore, NodeFact

OCR_FIELD_LABELS: tuple[tuple[str, str], ...] = (
    ("card_number", "Card number (OCR)"),
    ("classification", "Classification (OCR)"),
    ("author", "Artist / author (OCR)"),
    ("subject", "Subject (OCR)"),
    ("measurements", "Measurements (OCR)"),
    ("material", "Material (OCR)"),
    ("presumed_owner", "Presumed owner (OCR)"),
    ("history_ownership", "History / ownership (OCR)"),
    ("depot_possessor", "Depot / possessor (OCR)"),
    ("depot_cat", "Depot catalogue (OCR)"),
    ("arrival_date", "Arrival date (OCR)"),
    ("arrival_condition", "Arrival condition (OCR)"),
    ("exit", "Exit / restitution (OCR)"),
    ("movements", "Movements (OCR)"),
    ("location", "Location (OCR)"),
    ("identifying_marks", "Identifying marks (OCR)"),
    ("inv_no", "Inventory number (OCR)"),
    ("cat_no", "Catalogue number (OCR)"),
    ("claim_no", "Claim number (OCR)"),
    ("description", "Description (OCR)"),
    ("bibliography", "Bibliography (OCR)"),
)

_OCR_LABEL_SET = frozenset({lbl for _, lbl in OCR_FIELD_LABELS} | {"OCR adapter", "OCR model", "OCR family"})
_NOISY_AUTHOR_RE = re.compile(r"^(?:unclassified|hicog|unknown|none|n/a|null|-+)$", re.I)


def short_adapter_name(adapter_path: str, family: str = "") -> str:
    raw = str(adapter_path or "").strip()
    if raw:
        parts = [p for p in Path(raw).parts if p and p not in ("/", "adapter")]
        if parts:
            return parts[-1]
    return f"{family}_lora" if family else "qwen25_vl_7b_lora"


def load_vlm_jsonl_records(paths: Iterable[Path]) -> dict[str, dict[str, Any]]:
    """Load and deduplicate VLM extraction JSONL files by NARA ``naid``."""
    by_naid: dict[str, dict[str, Any]] = {}
    for path in paths:
        if not path.is_file():
            continue
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                naid = str(row.get("naid") or "").strip()
                lf = row.get("lora_fields")
                if not naid or not isinstance(lf, Mapping):
                    continue
                non_empty = sum(1 for v in lf.values() if v not in (None, "", [], {}))
                if non_empty == 0:
                    continue
                prev = by_naid.get(naid)
                if prev is None or non_empty > prev["_non_empty"]:
                    by_naid[naid] = {
                        "naid": naid,
                        "series": str(row.get("series") or "").strip(),
                        "family": str(row.get("family") or "").strip(),
                        "munich_no": str(row.get("munich_no") or "").strip(),
                        "model": str(row.get("model") or "Qwen/Qwen2.5-VL-7B-Instruct").strip(),
                        "adapter": short_adapter_name(str(row.get("adapter") or ""), str(row.get("family") or "")),
                        "lora_fields": {str(k): str(v).strip() for k, v in lf.items() if v not in (None, "", [], {})},
                        "_non_empty": non_empty,
                    }
    return by_naid


def merge_ocr_into_card_attrs(
    naid: str,
    existing_attrs: Mapping[str, Any] | None,
    vlm_row: Mapping[str, Any],
) -> dict[str, Any]:
    """Merge clearly attributed VLM LoRA OCR fields onto an Akmon ``provenance_record`` node."""
    rid = f"card:{naid}"
    base = dict(existing_attrs or {})
    raw_body = base.get("body_json")
    try:
        body = json.loads(raw_body) if isinstance(raw_body, str) else (dict(raw_body) if isinstance(raw_body, Mapping) else {})
    except Exception:
        body = {}

    lf: Mapping[str, str] = vlm_row.get("lora_fields") or {}
    adapter_name = str(vlm_row.get("adapter") or "qwen25_vl_7b_lora")
    model_name = str(vlm_row.get("model") or "Qwen/Qwen2.5-VL-7B-Instruct")
    family = str(vlm_row.get("family") or "")

    # Preserve all non-OCR existing fields untouched; replace any prior OCR fields cleanly
    existing_fields = [
        f for f in (body.get("fields") or [])
        if isinstance(f, Mapping) and str(f.get("label") or "") not in _OCR_LABEL_SET
    ]
    ocr_fields: list[dict[str, str]] = [
        {"label": "OCR adapter", "value": adapter_name},
        {"label": "OCR model", "value": model_name},
    ]
    if family:
        ocr_fields.append({"label": "OCR family", "value": family})
    for key, label in OCR_FIELD_LABELS:
        val = str(lf.get(key) or "").strip()
        if val:
            ocr_fields.append({"label": label, "value": val[:2000]})

    title = str(base.get("title") or body.get("title") or lf.get("subject") or f"Property card {naid}").strip()
    artist = str(base.get("artist") or body.get("artist") or "").strip()
    ocr_author = str(lf.get("author") or "").strip()
    if not artist and ocr_author and not _NOISY_AUTHOR_RE.match(ocr_author):
        artist = ocr_author[:300]

    source = body.get("source") if isinstance(body.get("source"), Mapping) else {
        "name": str(base.get("source_name") or "National Archives RG 260 property card"),
        "ref": naid,
        "url": f"https://catalog.archives.gov/id/{naid}",
    }

    body["id"] = rid
    body["kind"] = str(base.get("kind") or body.get("kind") or "card")
    body["kind_label"] = str(base.get("kind_label") or body.get("kind_label") or "National Archives card")
    body["title"] = title
    body["artist"] = artist
    body["source"] = dict(source)
    body["fields"] = existing_fields + ocr_fields

    # Build rich BM25 text incorporating OCR-extracted owner, history, artist, subject, depot, and card number
    text_parts = [
        rid,
        title,
        artist,
        str(base.get("source_name") or source.get("name") or ""),
        lf.get("card_number", ""),
        lf.get("subject", ""),
        lf.get("presumed_owner", ""),
        lf.get("history_ownership", ""),
        lf.get("depot_possessor", ""),
        lf.get("location", ""),
        lf.get("exit", ""),
    ]
    bm25_text = " ".join(p.strip() for p in text_parts if p and p.strip())[:6000]

    merged = {
        **base,
        "record_id": rid,
        "kind": str(body["kind"]),
        "kind_label": str(body["kind_label"]),
        "title": title,
        "artist": artist,
        "source_name": str(source.get("name") or base.get("source_name") or "National Archives RG 260"),
        "ocr_adapter": adapter_name,
        "ocr_model": model_name,
        "ocr_family": family,
        "presumed_owner_ocr": str(lf.get("presumed_owner") or "")[:1000],
        "history_ownership_ocr": str(lf.get("history_ownership") or "")[:2000],
        "body_json": json.dumps(body, ensure_ascii=False),
        "text": bm25_text,
    }
    return merged


def ingest_vlm_ocr_to_akmon(
    dsn: str,
    jsonl_paths: list[Path],
    *,
    branch: str = "default",
    batch_size: int = 5000,
    publish: bool = False,
) -> dict[str, Any]:
    t0 = time.monotonic()
    records = load_vlm_jsonl_records(jsonl_paths)
    print(f"[akmon-vlm] Loaded {len(records):,} unique NARA cards from {len(jsonl_paths)} JSONL files", flush=True)
    if not records:
        return {"loaded": 0, "updated_existing": 0, "created_new": 0}

    store = ChronosGraphStore.connect(dsn, backend="interval", ensure_schema=True)
    try:
        with psycopg.connect(dsn) as conn:
            cat_row = conn.execute(
                "SELECT max(catalog_version_id) FROM okg.catalog_versions WHERE status = 'applied'"
            ).fetchone()
            cat_ver = int(cat_row[0]) if cat_row and cat_row[0] else None
            store._catalog_version_id = cat_ver

            tbl = conn.execute(
                "SELECT tablename FROM pg_indexes WHERE schemaname='public' AND indexname ~ 'node_text_bm25_visible$' LIMIT 1"
            ).fetchone()[0]

            target_node_ids = [f"provrec:card:{naid}" for naid in records]
            existing_map: dict[str, dict[str, Any]] = {}
            for i in range(0, len(target_node_ids), 10_000):
                chunk = target_node_ids[i : i + 10_000]
                for nid, attrs in conn.execute(
                    f"SELECT node_id, attrs FROM public.{tbl} WHERE deleted = FALSE AND node_id = ANY(%s)",
                    (chunk,),
                ).fetchall():
                    existing_map[str(nid)] = attrs if isinstance(attrs, dict) else {}

        print(
            f"[akmon-vlm] Matched {len(existing_map):,} existing Akmon card nodes "
            f"({len(records) - len(existing_map):,} new card nodes)",
            flush=True,
        )

        obs = datetime.now(timezone.utc)
        run_id = f"run:verso_vlm_ocr:{int(t0)}"
        facts_buf: list[NodeFact] = []
        applied = 0
        updated_existing = 0
        created_new = 0
        by_adapter: dict[str, int] = {}

        for naid, vlm_row in records.items():
            nid = f"provrec:card:{naid}"
            ex = existing_map.get(nid)
            if ex is not None:
                updated_existing += 1
            else:
                created_new += 1
            adapter_name = vlm_row["adapter"]
            by_adapter[adapter_name] = by_adapter.get(adapter_name, 0) + 1
            merged_attrs = merge_ocr_into_card_attrs(naid, ex, vlm_row)
            facts_buf.append(
                NodeFact(
                    node_id=nid,
                    subtype="provenance_record",
                    attrs=merged_attrs,
                    source_record_id={"record_id": f"card:{naid}", "ocr_adapter": adapter_name},
                    source_revision={"v": "vlm_lora_1"},
                )
            )
            if len(facts_buf) >= batch_size:
                store.apply_facts(
                    facts_buf,
                    branch=branch,
                    source="system:verso_vlm_ocr",
                    run_id=run_id,
                    observed_at=obs,
                    strict_endpoints=False,
                )
                applied += len(facts_buf)
                facts_buf.clear()
                print(f"  [akmon-vlm] Applied {applied:,}/{len(records):,} cards ({applied / max(time.monotonic()-t0, 1e-3):.0f}/s)...", flush=True)

        if facts_buf:
            store.apply_facts(
                facts_buf,
                branch=branch,
                source="system:verso_vlm_ocr",
                run_id=run_id,
                observed_at=obs,
                strict_endpoints=False,
            )
            applied += len(facts_buf)

        summary: dict[str, Any] = {
            "loaded": len(records),
            "applied": applied,
            "updated_existing": updated_existing,
            "created_new": created_new,
            "by_adapter": by_adapter,
            "elapsed_s": round(time.monotonic() - t0, 1),
        }

        if publish:
            gen_id = store.checkpoint_generation(
                deployment_name="provenance",
                branch=branch,
                catalog_version_id=cat_ver,
                status="published",
                metadata={"source": "akmon_vlm_ocr_ingest", "summary": summary},
            )
            from okg.substrate.attributes import materialize_effective_attributes_for_generation

            with psycopg.connect(dsn) as mconn:
                ov = materialize_effective_attributes_for_generation(mconn, generation_id=gen_id)
                summary["overlay_materialization"] = ov
            summary["published_generation_id"] = gen_id
            print(f"[akmon-vlm] PUBLISHED Akmon generation: {gen_id}", flush=True)

        return summary
    finally:
        store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest bulk VLM LoRA OCR JSONL outputs into Akmon Chronos.")
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--jsonl", nargs="+", type=Path, required=True)
    parser.add_argument("--branch", default="default")
    parser.add_argument("--batch-size", type=int, default=5000)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    res = ingest_vlm_ocr_to_akmon(
        args.dsn,
        args.jsonl,
        branch=args.branch,
        batch_size=args.batch_size,
        publish=args.publish,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
