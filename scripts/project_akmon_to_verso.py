#!/usr/bin/env python3
"""Direct Akmon / provenance_sources -> verso_serve PostgreSQL projector.

Retires the 7.3 GB intermediate ``records.sqlite`` batch export by projecting
public-safe records straight from an Akmon published generation (or promoted
``provenance_sources`` connectors) into Verso's ``verso_serve`` PostgreSQL tables,
enforcing the exact same epistemic and rights checks (no opaque match scores,
no private street addresses, explicit researcher-lead disclaimers).

Usage::

    # Project promoted provenance_sources directly into verso_serve:
    uv run python scripts/project_akmon_to_verso.py \
        --verso-dsn postgresql://verso_dev:...@127.0.0.1:5433/verso_dev \
        --akmon-dsn postgresql://okg_mcp:...@127.0.0.1:5433/almagest \
        --generation okg:provenance:branch:default:gen:... \
        [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.load_verso_postgres import _refresh_config_cache

#: Never leak opaque automated match scores or restricted fields into public serving rows.
FORBIDDEN_ATTR_KEYS = frozenset({"match_score", "persecuted", "private_address", "phone", "telephone"})

#: Mapping from Akmon Concord typed item subtypes to Verso serving record kinds.
SUBTYPE_TO_KIND: dict[str, tuple[str, str]] = {
    "wprov_property_card": ("card", "National Archives card"),
    "wprov_french_notice": ("notice", "French notice"),
    "wprov_museum_painting": ("museum", "Museum painting"),
    "wprov_stated_number": ("wikidata", "Wikidata item"),
    "wprov_ledger_entry": ("ledger", "Dealer ledger entry"),
    "wprov_photo_link": ("photo", "Munich photo"),
    "wprov_commission_ruling": ("commission_ruling", "Commission ruling"),
    "wprov_lostart_report": ("lostart_report", "LostArt.de report"),
    "wprov_loss_entry": ("loss_entry", "French loss entry"),
}

LEAD_SUBTYPES = frozenset({"wprov_commission_ruling", "wprov_lostart_report", "wprov_loss_entry"})
_PHONE_RE = re.compile(r"\b(?:\+?\d[\d\s().-]{7,}\d)\b")


def sanitize_attrs(attrs: dict[str, Any]) -> dict[str, Any]:
    """Strip forbidden keys (match_score, persecuted, private contact details) before public serving."""
    clean: dict[str, Any] = {}
    for k, v in attrs.items():
        if k in FORBIDDEN_ATTR_KEYS or k.startswith("_"):
            continue
        if isinstance(v, str) and k in ("reporter_verbatim", "owner_verbatim"):
            v = _PHONE_RE.sub("[redacted]", v)
        clean[k] = v
    return clean


def project_node_to_verso_record(node_id: str, subtype: str, raw_attrs: dict[str, Any]) -> dict[str, Any] | None:
    """Convert one Akmon typed compliance node into a clean verso_serve record dict."""
    mapping = SUBTYPE_TO_KIND.get(subtype)
    if mapping is None:
        return None
    kind, kind_label = mapping
    attrs = sanitize_attrs(raw_attrs)

    # Derive stable Verso record ID
    if subtype == "wprov_property_card" and attrs.get("naid"):
        rid = f"card:{attrs['naid']}"
    elif subtype == "wprov_french_notice" and attrs.get("ref"):
        rid = f"notice:{attrs['ref']}"
    elif subtype == "wprov_museum_painting" and attrs.get("institution") and attrs.get("object_id"):
        rid = f"museum:{attrs['institution']}:{attrs['object_id']}"
    elif subtype == "wprov_stated_number" and attrs.get("qid"):
        rid = f"wikidata:{attrs['qid']}"
    elif subtype == "wprov_commission_ruling" and attrs.get("case_id"):
        rid = f"ruling:{attrs['case_id']}"
    elif subtype == "wprov_lostart_report" and attrs.get("lostart_id"):
        rid = f"lostart:{attrs['lostart_id']}"
    else:
        rid = f"{kind}:{node_id.split(':')[-1]}"

    title = str(
        attrs.get("title")
        or attrs.get("title_verbatim")
        or attrs.get("subject_verbatim")
        or attrs.get("case_title")
        or rid
    ).strip()
    artist = str(
        attrs.get("artist_names")
        or attrs.get("artist_verbatim")
        or attrs.get("creator_names")
        or ""
    ).strip()

    fields: list[dict[str, str]] = []
    for k, v in attrs.items():
        if v in (None, "", [], {}):
            continue
        label = k.replace("_verbatim", "").replace("_", " ").strip().capitalize()
        if k == "presumed_owner_ocr":
            label = "Presumed owner (OCR)"
        elif k == "history_ownership_ocr":
            label = "History / ownership (OCR)"
        elif k == "ocr_adapter":
            label = "OCR adapter"
        val_str = ", ".join(str(x) for x in v) if isinstance(v, list) else str(v)
        fields.append({"label": label, "value": val_str})

    source_name = str(attrs.get("institution") or attrs.get("body") or attrs.get("series") or kind_label)
    ref = str(attrs.get("accession_number") or attrs.get("card_number_verbatim") or attrs.get("ref") or attrs.get("case_id") or rid)
    source = {"name": source_name, "ref": ref, **({"url": str(attrs["url"])} if attrs.get("url") else {})}

    numbers: list[dict[str, str]] = []
    entity = str(attrs.get("entity") or "")
    if entity.startswith("munich:"):
        num = entity.split(":", 1)[1]
        numbers.append({"kind": "munich", "norm": num, "verbatim": num, "how": "stated"})
    elif entity.startswith("notice:"):
        num = entity.split(":", 1)[1]
        numbers.append({"kind": "mnr", "norm": num, "verbatim": num, "how": "stated"})

    body: dict[str, Any] = {
        "id": rid,
        "kind": kind,
        "kind_label": kind_label,
        "title": title,
        "artist": artist,
        "source": source,
        "fields": fields,
        "numbers": numbers,
        "compare": {"title": [title], **({"artist": [artist]} if artist else {})},
        "images": [],
        "reading": [],
    }
    if subtype in LEAD_SUBTYPES:
        body["kind_note"] = (
            "Reported loss, claim, or commission opinion for researcher verification — "
            "never an automated determination of ownership or wartime looting."
        )

    return {
        "id": rid,
        "kind": kind,
        "kind_label": kind_label,
        "title": title,
        "artist": artist,
        "source": source,
        "body": body,
        "numbers": numbers,
        "search_text": " ".join([title, artist, ref, source_name, " ".join(f["value"] for f in fields[:10])]),
    }


def project_from_akmon(akmon_dsn: str, verso_dsn: str, generation: str, *, subtypes: list[str] | None = None, limit: int = 0, dry_run: bool = False) -> dict[str, int]:
    """Stream published typed nodes from Akmon Postgres directly into Verso's verso_serve schema."""
    t0 = time.monotonic()
    wanted = subtypes or list(SUBTYPE_TO_KIND.keys())
    counts: dict[str, int] = {"scanned": 0, "projected": 0, "skipped": 0}

    with psycopg.connect(akmon_dsn, row_factory=dict_row) as src_pg:
        sql = """
            SELECT n.node_id, n.node_type AS subtype, n.attrs
            FROM okg.nodes n
            WHERE n.generation_id = %s AND n.node_type = ANY(%s)
        """
        params: list[Any] = [generation, wanted]
        if limit > 0:
            sql += " LIMIT %s"
            params.append(limit)

        rows = src_pg.execute(sql, params)
        if dry_run:
            for row in rows:
                counts["scanned"] += 1
                rec = project_node_to_verso_record(row["node_id"], row["subtype"], row["attrs"] or {})
                if rec:
                    counts["projected"] += 1
                else:
                    counts["skipped"] += 1
            print(f"[project-akmon dry-run] {counts} in {time.monotonic()-t0:.1f}s")
            return counts

        with psycopg.connect(verso_dsn, autocommit=False) as dst_pg:
            for row in rows:
                counts["scanned"] += 1
                rec = project_node_to_verso_record(row["node_id"], row["subtype"], row["attrs"] or {})
                if rec is None:
                    counts["skipped"] += 1
                    continue
                dst_pg.execute(
                    """
                    INSERT INTO verso_serve.records (id, kind, kind_label, title, artist, source, thumb, has_image, picture_file, body, search_vec)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, NULL, FALSE, '', %s::jsonb, to_tsvector('simple', %s))
                    ON CONFLICT (id) DO UPDATE SET
                        kind = EXCLUDED.kind, kind_label = EXCLUDED.kind_label,
                        title = EXCLUDED.title, artist = EXCLUDED.artist,
                        source = EXCLUDED.source, body = EXCLUDED.body, search_vec = EXCLUDED.search_vec
                    """,
                    (
                        rec["id"], rec["kind"], rec["kind_label"], rec["title"], rec["artist"],
                        json.dumps(rec["source"], ensure_ascii=False),
                        json.dumps(rec["body"], ensure_ascii=False),
                        rec["search_text"],
                    ),
                )
                dst_pg.execute(
                    """
                    INSERT INTO verso_serve.works (
                        id, is_work, title, artist, primary_kind, kind_label, record_ids, source_kinds, search_vec
                    )
                    VALUES (%s, TRUE, %s, %s, %s, %s, ARRAY[%s], ARRAY[%s], to_tsvector('simple', %s))
                    ON CONFLICT (id) DO UPDATE SET
                        title = EXCLUDED.title, artist = EXCLUDED.artist, search_vec = EXCLUDED.search_vec
                    """,
                    (
                        rec["id"], rec["title"], rec["artist"], rec["kind"], rec["kind_label"],
                        rec["id"], rec["kind"], rec["search_text"],
                    ),
                )
                counts["projected"] += 1
                if counts["projected"] % 1000 == 0:
                    dst_pg.commit()
            _refresh_config_cache(dst_pg)
            dst_pg.commit()
    print(f"[project-akmon] {counts} in {time.monotonic()-t0:.1f}s")
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Project Akmon published provenance nodes directly into Verso PostgreSQL.")
    parser.add_argument("--akmon-dsn", required=True, help="Read-only Akmon PostgreSQL DSN")
    parser.add_argument("--verso-dsn", required=True, help="Target Verso PostgreSQL DSN")
    parser.add_argument("--generation", required=True, help="Published Akmon generation ID to project")
    parser.add_argument("--subtypes", default="", help="Optional comma-separated subtypes (default: all supported)")
    parser.add_argument("--limit", type=int, default=0, help="Optional row limit for smoke runs")
    parser.add_argument("--dry-run", action="store_true", help="Validate projection without writing")
    args = parser.parse_args()
    subtypes = [s.strip() for s in args.subtypes.split(",") if s.strip()] or None
    project_from_akmon(args.akmon_dsn, args.verso_dsn, args.generation, subtypes=subtypes, limit=args.limit, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
