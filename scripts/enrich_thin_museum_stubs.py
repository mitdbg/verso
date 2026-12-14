#!/usr/bin/env python3
"""Enrich thin museum stub records (pinakothek_bstgs + rijksmuseum_lido) from local raw dumps.

Streams Pinakothek Munich HTML dumps (/srv/almagest/raw/provenance/records/pinakothek_bstgs/artwork/*.html.gz)
and Rijksmuseum LIDO 2020 XML (/srv/almagest/raw/provenance/records/rijksmuseum_lido2020/202001-rma-lido-collection.zip)
with O(1) memory (clearing XML elements on every record) to backfill missing artist, creation date,
medium, dimensions, inventory number, object type, and acquisition/provenance fields in ``verso_serve.records``.

Optionally (--sync-akmon) materializes newly discovered ``Person`` + ``attributed_to`` + AAT ``classified_as``
facts directly into Akmon Chronos and publishes a new generation.
"""
from __future__ import annotations

import argparse
import glob
import gzip
import html as html_mod
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import psycopg

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "deployment" / "provenance") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "deployment" / "provenance"))

LIDO_NS = "{http://www.lido-schema.org}"

PINAKOTHEK_FIELD_MAP = {
    "Material / Technik / Bildträger": "Medium",
    "Maße des Objekts": "Dimensions",
    "Gattung": "Object type",
    "Inventarnummer": "Inventory number",
    "Erwerb": "Acquisition / Provenance",
    "Provenienz": "Provenance",
    "Bestand": "Collection",
    "Datierung": "Date",
    "Entstehung": "Date",
}

PINAKOTHEK_STOP_HEADINGS = frozenset({
    "Ausgestellt",
    "Referat",
    "Zitiervorschlag",
    "Folgende Kunstwerke könnten Sie auch interessieren:",
    "Beliebte Alben",
    "Kontakt",
    "Impressum",
    "Datenschutz",
    "Beschreibung",
    "Literatur",
    "Ausstellungen",
    "Signatur",
    "Inschriften",
    "Bildrechte",
    *PINAKOTHEK_FIELD_MAP.keys(),
})


def parse_pinakothek_html(raw_html: str) -> dict[str, Any]:
    """Extract artist, date, inventory number, medium, dimensions, object type, and provenance."""
    txt = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.S | re.I)
    txt = re.sub(r"<[^>]+>", "\n", txt)
    lines = [html_mod.unescape(x).strip() for x in txt.splitlines()]
    lines = [re.sub(r"\s+", " ", x) for x in lines if x]

    fields: dict[str, str] = {}
    citation = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        if line in PINAKOTHEK_FIELD_MAP:
            target = PINAKOTHEK_FIELD_MAP[line]
            vals: list[str] = []
            j = i + 1
            while j < len(lines) and lines[j] not in PINAKOTHEK_STOP_HEADINGS and len(vals) < 6:
                if lines[j].startswith(("https://", "http://", "(Zuletzt aktualisiert")):
                    break
                vals.append(lines[j])
                j += 1
            if vals:
                fields[target] = "; ".join(vals)[:1200]
            i = j
            continue
        if line == "Zitiervorschlag" and i + 1 < len(lines):
            citation = lines[i + 1]
        i += 1

    # Extract artist and date cleanly from citation line ("Artist, Title, Date, Bayerische Staatsgemäldesammlungen...")
    artist = ""
    date_str = fields.get("Date", "")
    if citation:
        # Remove trailing institutional credit
        head = re.split(r",\s*Bayerische Staatsgemäldesammlungen", citation, maxsplit=1)[0].strip()
        parts = [p.strip() for p in head.split(",") if p.strip()]
        if len(parts) >= 2:
            cand_artist = parts[0]
            if not re.match(r"^(?:unbekannt|anonym|ohne\s+angabe|\d)", cand_artist, re.I) and len(cand_artist) <= 120:
                artist = cand_artist
            if not date_str and len(parts) >= 3 and re.search(r"\b1[3-9]\d{2}|20[0-2]\d\b", parts[-1]):
                date_str = parts[-1]

    # Fallback: line immediately after Bildrechte / Whatsapp and before lifespan "(18..-19..)"
    if not artist:
        for idx, line in enumerate(lines[:45]):
            if re.match(r"^\(\d{4}\s*[-–]\s*\d{0,4}\)$", line) and idx > 0:
                prev = lines[idx - 1]
                if len(prev) >= 3 and prev not in ("Whatsapp", "email", "Teilen", "Zum Album") and not prev.startswith("Bildrechte"):
                    artist = prev[:120]
                    break

    if date_str and "Date" not in fields:
        fields["Date"] = date_str[:120]

    return {"artist": artist, "fields": fields}


def enrich_pinakothek(dsn: str, raw_dir: Path, *, dry_run: bool = False) -> tuple[int, list[tuple[str, str, str]]]:
    """Return ``(updated_count, [(record_id, artist, object_type), ...])``."""
    t0 = time.monotonic()
    files = sorted(glob.glob(str(raw_dir / "artwork" / "*.html.gz")))
    if not files:
        print(f"[pinakothek] No HTML files found under {raw_dir}/artwork", flush=True)
        return 0, []

    with psycopg.connect(dsn) as conn:
        existing = {
            str(r[0]): (str(r[1] or ""), r[2] if isinstance(r[2], dict) else {})
            for r in conn.execute(
                "SELECT id, artist, body FROM verso_serve.records WHERE kind = 'pinakothek_bstgs'"
            ).fetchall()
        }
        print(f"[pinakothek] {len(existing):,} DB records, {len(files):,} raw HTML files", flush=True)

        updates: list[tuple[str, str, str, str]] = []
        enriched_meta: list[tuple[str, str, str]] = []
        for fp in files:
            code = Path(fp).name.removesuffix(".html.gz")
            rid = f"pinakothek:{code}"
            if rid not in existing:
                continue
            cur_artist, body = existing[rid]
            try:
                raw_html = gzip.open(fp, "rt", encoding="utf-8", errors="ignore").read()
            except Exception:
                continue
            parsed = parse_pinakothek_html(raw_html)
            new_artist = parsed["artist"] or cur_artist
            new_fields_map: dict[str, str] = parsed["fields"]
            if not new_artist and not new_fields_map:
                continue

            orig_fields = [f for f in (body.get("fields") or []) if isinstance(f, dict)]
            have_labels = {str(f.get("label") or "") for f in orig_fields}
            merged_fields = list(orig_fields)
            for lbl, val in new_fields_map.items():
                if lbl not in have_labels and val:
                    merged_fields.append({"label": lbl, "value": val})
            new_body = dict(body)
            new_body["artist"] = new_artist or None
            new_body["fields"] = merged_fields

            # Refresh search text with artist + provenance + inventory number
            extra_txt = " ".join(
                v for v in (
                    new_artist,
                    new_fields_map.get("Inventory number", ""),
                    new_fields_map.get("Acquisition / Provenance", ""),
                    new_fields_map.get("Provenance", ""),
                    new_fields_map.get("Object type", ""),
                )
                if v
            )
            updates.append((new_artist, json.dumps(new_body, ensure_ascii=False), extra_txt, rid))
            enriched_meta.append((rid, new_artist, new_fields_map.get("Object type", "")))

        if not dry_run and updates:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    UPDATE verso_serve.records
                    SET artist = %s,
                        body = %s::jsonb,
                        search_vec = to_tsvector('simple', verso_serve.fold_text(coalesce(title, '') || ' ' || coalesce(%s, '') || ' ' || coalesce(%s, '')))
                    WHERE id = %s
                    """,
                    [(a, b, a, ex, rid) for (a, b, ex, rid) in updates],
                )
                cur.executemany(
                    """
                    UPDATE verso_serve.works
                    SET artist = %s,
                        search_vec = to_tsvector('simple', verso_serve.fold_text(coalesce(title, '') || ' ' || coalesce(%s, '') || ' ' || coalesce(%s, '')))
                    WHERE id = %s
                    """,
                    [(a, a, ex, rid) for (a, _b, ex, rid) in updates],
                )
            conn.commit()
    with_artist = sum(1 for _, a, _ in enriched_meta if a)
    print(
        f"[pinakothek] {'DRY-RUN' if dry_run else 'UPDATED'} {len(updates):,} records "
        f"({with_artist:,} with artist) in {time.monotonic() - t0:.1f}s",
        flush=True,
    )
    return len(updates), enriched_meta


def _extract_lido_record(elem: ET.Element) -> tuple[str, str, dict[str, str]]:
    """Extract (work_id, artist, fields_dict) from a single <lido:lido> element."""
    work_id = ""
    for wid_el in elem.findall(f".//{LIDO_NS}repositorySet/{LIDO_NS}workID"):
        txt = (wid_el.text or "").strip()
        if txt:
            work_id = txt
            break
    if not work_id:
        return "", "", {}

    artist = ""
    date_val = ""
    medium_val = ""
    acq_val = ""

    for ev in elem.findall(f".//{LIDO_NS}eventSet/{LIDO_NS}event"):
        ev_type_terms = " ".join(
            (t.text or "").lower()
            for t in ev.findall(f"{LIDO_NS}eventType/{LIDO_NS}term")
        )
        is_creation = any(k in ev_type_terms for k in ("production", "creation", "vervaardiging"))
        is_acq = any(k in ev_type_terms for k in ("acquisition", "verwerving", "provenance"))

        if is_creation:
            if not artist:
                for act in ev.findall(f".//{LIDO_NS}eventActor/{LIDO_NS}actorInRole"):
                    names = [
                        (n.text or "").strip()
                        for n in act.findall(f"{LIDO_NS}actor/{LIDO_NS}nameActorSet/{LIDO_NS}appellationValue")
                        if (n.text or "").strip()
                    ]
                    # Prefer preferred/non-anonymous name
                    cand = next(
                        (n for n in names if n.lower() not in ("anoniem", "anonymous", "onbekend", "unknown")),
                        "",
                    )
                    if cand:
                        artist = cand[:180]
                        break
            if not date_val:
                dd = ev.find(f"{LIDO_NS}eventDate/{LIDO_NS}displayDate")
                if dd is not None and (dd.text or "").strip():
                    date_val = (dd.text or "").strip()[:120]
            if not medium_val:
                mats = [
                    (m.text or "").strip()
                    for m in ev.findall(f".//{LIDO_NS}eventMaterialsTech/{LIDO_NS}displayMaterialsTech")
                    if (m.text or "").strip()
                ]
                if mats:
                    medium_val = "; ".join(dict.fromkeys(mats))[:300]

        if is_acq and not acq_val:
            descs = [
                (d.text or "").strip()
                for d in ev.findall(f".//{LIDO_NS}eventDescriptionSet/{LIDO_NS}descriptiveNoteValue")
                if (d.text or "").strip()
            ]
            dd = ev.find(f"{LIDO_NS}eventDate/{LIDO_NS}displayDate")
            dt_s = (dd.text or "").strip() if dd is not None else ""
            if descs or dt_s:
                acq_val = " — ".join(p for p in (dt_s, "; ".join(descs)) if p)[:800]

    fields: dict[str, str] = {}
    if date_val:
        fields["Date"] = date_val
    if medium_val:
        fields["Medium"] = medium_val
    if acq_val:
        fields["Acquisition / Provenance"] = acq_val
    return work_id, artist, fields


def enrich_rijksmuseum(dsn: str, zip_path: Path, *, dry_run: bool = False) -> tuple[int, list[tuple[str, str, str]]]:
    """Stream 202001-rma-lido-collection.zip with O(1) memory to enrich DB rijksmuseum_lido rows."""
    t0 = time.monotonic()
    if not zip_path.is_file():
        print(f"[rijksmuseum] Zip not found: {zip_path}", flush=True)
        return 0, []

    with psycopg.connect(dsn) as conn:
        existing = {
            str(r[0]).removeprefix("rijks:"): (str(r[0]), str(r[1] or ""), r[2] if isinstance(r[2], dict) else {})
            for r in conn.execute(
                "SELECT id, artist, body FROM verso_serve.records WHERE kind = 'rijksmuseum_lido'"
            ).fetchall()
        }
        print(f"[rijksmuseum] Target DB records: {len(existing):,}", flush=True)

        pending_updates: list[tuple[str, str, str, str]] = []
        enriched_meta: list[tuple[str, str, str]] = []
        scanned = 0
        matched = 0

        def _flush() -> None:
            if not pending_updates or dry_run:
                pending_updates.clear()
                return
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    UPDATE verso_serve.records
                    SET artist = %s,
                        body = %s::jsonb,
                        search_vec = to_tsvector('simple', verso_serve.fold_text(coalesce(title, '') || ' ' || coalesce(%s, '') || ' ' || coalesce(%s, '')))
                    WHERE id = %s
                    """,
                    [(a, b, a, ex, rid) for (a, b, ex, rid) in pending_updates],
                )
                cur.executemany(
                    """
                    UPDATE verso_serve.works
                    SET artist = %s,
                        search_vec = to_tsvector('simple', verso_serve.fold_text(coalesce(title, '') || ' ' || coalesce(%s, '') || ' ' || coalesce(%s, '')))
                    WHERE id = %s
                    """,
                    [(a, a, ex, rid) for (a, _b, ex, rid) in pending_updates],
                )
            conn.commit()
            pending_updates.clear()

        with zipfile.ZipFile(zip_path) as zf:
            xml_name = next((n for n in zf.namelist() if n.endswith(".xml")), None)
            if not xml_name:
                return 0, []
            with zf.open(xml_name) as fh:
                for _ev, elem in ET.iterparse(fh, events=("end",)):
                    if elem.tag != f"{LIDO_NS}lido":
                        continue
                    scanned += 1
                    wid, artist, new_fields = _extract_lido_record(elem)
                    elem.clear()
                    if wid and wid in existing:
                        rid, cur_artist, body = existing.pop(wid)
                        final_artist = artist or cur_artist
                        if final_artist or new_fields:
                            orig_fields = [f for f in (body.get("fields") or []) if isinstance(f, dict)]
                            have = {str(f.get("label") or "") for f in orig_fields}
                            merged = list(orig_fields)
                            for lbl, val in new_fields.items():
                                if lbl not in have and val:
                                    merged.append({"label": lbl, "value": val})
                            new_body = dict(body)
                            new_body["artist"] = final_artist or None
                            new_body["fields"] = merged
                            extra_txt = " ".join(v for v in (final_artist, new_fields.get("Date", ""), new_fields.get("Medium", ""), new_fields.get("Acquisition / Provenance", "")) if v)
                            pending_updates.append((final_artist, json.dumps(new_body, ensure_ascii=False), extra_txt, rid))
                            enriched_meta.append((rid, final_artist, ""))
                            matched += 1
                            if len(pending_updates) >= 2000:
                                _flush()
                    if scanned % 50_000 == 0:
                        print(
                            f"  [rijksmuseum] scanned={scanned:,} matched={matched:,} remaining={len(existing):,} ({time.monotonic()-t0:.1f}s)",
                            flush=True,
                        )
                    if not existing:
                        break
        _flush()

    with_artist = sum(1 for _, a, _ in enriched_meta if a)
    print(
        f"[rijksmuseum] {'DRY-RUN' if dry_run else 'UPDATED'} {matched:,} records "
        f"({with_artist:,} with artist) after scanning {scanned:,} LIDO XML items in {time.monotonic()-t0:.1f}s",
        flush=True,
    )
    return matched, enriched_meta


def sync_enriched_to_akmon(dsn: str, enriched_meta: list[tuple[str, str, str]]) -> None:
    """Emit Person + attributed_to + AAT classified_as facts for newly enriched records and publish."""
    from okg.substrate.attributes import materialize_effective_attributes_for_generation
    from okg.substrate.graph_store import ChronosGraphStore
    from okg.substrate.library.sources.base import EdgeFact, NodeFact
    import materialize_ontology_graph as MOG

    cat_vid = MOG._active_catalog_version_id(dsn)
    store = ChronosGraphStore.connect(dsn, backend="interval", ensure_schema=True)
    store._catalog_version_id = cat_vid
    try:
        nodes_by_id: dict[str, NodeFact] = {}
        edges: list[EdgeFact] = []
        for rid, artist, obj_type in enriched_meta:
            rec_nid = f"provrec:{rid}"
            if artist:
                cname, qual = MOG._clean_artist_name(artist)
                if cname:
                    pnid = f"person:{MOG._slug(cname)}"
                    if pnid not in nodes_by_id:
                        nodes_by_id[pnid] = NodeFact(
                            node_id=pnid,
                            subtype="person",
                            attrs={
                                "person_id": pnid.removeprefix("person:"),
                                "canonical_name": cname[:200],
                                "birth_year": "",
                                "death_year": "",
                                "nationality": "",
                                "aliases_json": "[]",
                                "source_actor_id": "",
                            },
                            source_record_id={"person_id": pnid},
                            source_revision={"v": "1"},
                        )
                    edges.append(
                        EdgeFact(
                            src=rec_nid,
                            dst=pnid,
                            edge_type="attributed_to",
                            attrs={"qualifier": qual, "basis": "thin_stub_enrichment"},
                            source_record_id={"attr": f"{rid}->{pnid}"},
                            source_revision={"v": "1"},
                        )
                    )
            if obj_type:
                aat = MOG._classify_aat(obj_type)
                if aat and any(c[0] == aat for c in MOG.AAT_CONCEPTS):
                    edges.append(
                        EdgeFact(
                            src=rec_nid,
                            dst=f"authority:aat:{aat}",
                            edge_type="classified_as",
                            attrs={"basis": "thin_stub_enrichment"},
                            source_record_id={"aat": f"{rid}->aat:{aat}"},
                            source_revision={"v": "1"},
                        )
                    )

        facts: list[NodeFact | EdgeFact] = [*nodes_by_id.values(), *edges]
        if not facts:
            print("[akmon] No new ontology facts to write.", flush=True)
            return
        print(f"[akmon] Writing {len(nodes_by_id):,} Person nodes + {len(edges):,} edges...", flush=True)
        MOG._apply_facts(store, facts, source="thin_stub_enrichment", label="museum_enrichment")

        gen_id = store.checkpoint_generation(
            deployment_name="provenance",
            branch="default",
            catalog_version_id=cat_vid,
            status="published",
            metadata={"source": "thin_stub_enrichment", "persons": len(nodes_by_id), "edges": len(edges)},
        )
        with psycopg.connect(dsn) as conn:
            materialize_effective_attributes_for_generation(conn, generation_id=gen_id)
            ntbl, etbl = MOG._chronos_tables(conn)
            n_nodes = int(conn.execute(f"SELECT count(*) FROM public.{ntbl} WHERE NOT deleted").fetchone()[0])
            n_edges = int(conn.execute(f"SELECT count(*) FROM public.{etbl} WHERE NOT deleted").fetchone()[0])
            for k, v in (
                ("akmon_store", "chronos"),
                ("akmon_generation_id", str(gen_id)),
                ("akmon_nodes", str(n_nodes)),
                ("akmon_edges", str(n_edges)),
            ):
                conn.execute(
                    "INSERT INTO verso_serve.meta (key, value) VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                    (k, v),
                )
            conn.commit()
        print(f"[akmon] Published generation {gen_id}: {n_nodes:,} nodes, {n_edges:,} edges", flush=True)
    finally:
        store.close()


def load_enriched_meta_from_db(dsn: str) -> list[tuple[str, str, str]]:
    """Read enriched artist + Object type directly from verso_serve.records for Akmon sync."""
    out: list[tuple[str, str, str]] = []
    with psycopg.connect(dsn) as conn:
        for rid, artist, flds in conn.execute(
            """
            SELECT id, artist, body->'fields'
            FROM verso_serve.records
            WHERE kind IN ('pinakothek_bstgs', 'rijksmuseum_lido')
              AND coalesce(artist, '') <> ''
            """
        ).fetchall():
            obj_type = ""
            for f in (flds or []):
                if isinstance(f, dict) and f.get("label") == "Object type":
                    obj_type = str(f.get("value") or "")
                    break
            out.append((str(rid), str(artist or ""), obj_type))
    print(f"[db-sync] Loaded {len(out):,} enriched museum records from Postgres", flush=True)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description="Enrich thin museum stubs (Pinakothek + Rijksmuseum LIDO).")
    p.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    p.add_argument("--pinakothek-dir", type=Path, default=Path("/srv/almagest/raw/provenance/records/pinakothek_bstgs"))
    p.add_argument("--rijks-zip", type=Path, default=Path("/srv/almagest/raw/provenance/records/rijksmuseum_lido2020/202001-rma-lido-collection.zip"))
    p.add_argument("--skip-pinakothek", action="store_true")
    p.add_argument("--skip-rijks", action="store_true")
    p.add_argument("--sync-akmon", action="store_true")
    p.add_argument("--sync-akmon-from-db", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    if not args.dsn:
        raise SystemExit("Provide --dsn or VERSO_PG_DSN")

    if args.sync_akmon_from_db:
        meta = load_enriched_meta_from_db(args.dsn)
        if not args.dry_run and meta:
            sync_enriched_to_akmon(args.dsn, meta)
        return

    all_meta: list[tuple[str, str, str]] = []
    if not args.skip_pinakothek:
        _, pmeta = enrich_pinakothek(args.dsn, args.pinakothek_dir, dry_run=args.dry_run)
        all_meta.extend(pmeta)
    if not args.skip_rijks:
        _, rmeta = enrich_rijksmuseum(args.dsn, args.rijks_zip, dry_run=args.dry_run)
        all_meta.extend(rmeta)
    if args.sync_akmon and not args.dry_run and all_meta:
        sync_enriched_to_akmon(args.dsn, all_meta)


if __name__ == "__main__":
    main()
