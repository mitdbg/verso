#!/usr/bin/env python3
"""Rebuild rich, accent-insensitive weighted search vectors, BM25, and trigram indexes on verso_serve.

Adds:
1. Pure IMMUTABLE ``verso_serve.fold_text(text)`` (European diacritic folding without superuser).
2. Enriched ``verso_serve.works`` search columns (numbers, actors/dealers, provenance/OCR fields,
   places, holder) with weighted ``search_vec`` (A/B/C), ``pg_textsearch`` BM25 index
   (``idx_vs_works_bm25``), and folded trigram indexes for typo tolerance.
3. Enriched ``verso_serve.records`` weighted ``search_vec`` + compact ``search_snippet`` for
   fast highlighted ``<mark>`` search snippets.
4. Folded trigram indexes on ``verso_serve.actors`` and ``verso_serve.places`` for instant omnibox
   typeahead.
"""
from __future__ import annotations

import argparse
import time
import psycopg

_FOLD_SRC = "áàâäãåāăąéèêëēĕėęěíìîïĩīĭįıóòôöõøōŏőúùûüũūŭůűųýÿŷçćĉċčñńņňłĺļľśŝşšźżžďđŕŗřťţŧğĝġģĥħĵķŵ"
_FOLD_DST = "aaaaaaaaaeeeeeeeeeiiiiiiiiiiooooooooouuuuuuuuuuyyycccccnnnnllllsssszzzddrrrtttgggghhjkw"
# Ensure exact 1:1 character alignment (9 a, 9 e, 9 i, 9 o, 10 u, 3 y, 5 c, 4 n, 4 l, 4 s, 3 z, 2 d, 3 r, 3 t, 4 g, 2 h, 1 j, 1 k, 1 w = 86)
_FOLD_DST = "a" * 9 + "e" * 9 + "i" * 9 + "o" * 9 + "u" * 10 + "y" * 3 + "c" * 5 + "n" * 4 + "l" * 4 + "s" * 4 + "z" * 3 + "d" * 2 + "r" * 3 + "t" * 3 + "g" * 4 + "h" * 2 + "jkw"
assert len(_FOLD_SRC) == len(_FOLD_DST), (len(_FOLD_SRC), len(_FOLD_DST))

FOLD_FN_SQL = f"""
CREATE OR REPLACE FUNCTION verso_serve.fold_text(s text)
RETURNS text
LANGUAGE sql
IMMUTABLE
STRICT
PARALLEL SAFE
AS $$
    SELECT replace(replace(replace(
        translate(lower(s), '{_FOLD_SRC}', '{_FOLD_DST}'),
        'ß', 'ss'),
        'æ', 'ae'),
        'œ', 'oe');
$$;
"""


def _ensure_columns(conn: psycopg.Connection) -> None:
    conn.execute(FOLD_FN_SQL)
    conn.execute("ALTER TABLE verso_serve.works ADD COLUMN IF NOT EXISTS search_text TEXT NOT NULL DEFAULT ''")
    conn.execute("ALTER TABLE verso_serve.works ADD COLUMN IF NOT EXISTS search_numbers TEXT NOT NULL DEFAULT ''")
    conn.execute("ALTER TABLE verso_serve.works ADD COLUMN IF NOT EXISTS search_actors TEXT NOT NULL DEFAULT ''")
    conn.execute("ALTER TABLE verso_serve.works ADD COLUMN IF NOT EXISTS search_provenance TEXT NOT NULL DEFAULT ''")
    conn.execute("ALTER TABLE verso_serve.records ADD COLUMN IF NOT EXISTS search_snippet TEXT NOT NULL DEFAULT ''")
    conn.commit()


def rebuild_works_search(dsn: str) -> None:
    t0 = time.monotonic()
    with psycopg.connect(dsn) as conn:
        _ensure_columns(conn)
        conn.execute("SET work_mem = '256MB'")
        conn.execute("SET maintenance_work_mem = '1GB'")

        print("[search-rebuild] Building temp _rec_work lookup table...", flush=True)
        conn.execute("DROP TABLE IF EXISTS pg_temp._rec_work")
        conn.execute(
            """
            CREATE TEMP TABLE _rec_work AS
            SELECT rid, w.id AS wid
            FROM verso_serve.works w, unnest(w.record_ids) AS rid
            """
        )
        conn.execute("CREATE INDEX ON _rec_work (rid)")
        conn.execute("ANALYZE _rec_work")
        conn.commit()
        print(f"[search-rebuild] _rec_work ready in {time.monotonic()-t0:.1f}s", flush=True)

        t1 = time.monotonic()
        print("[search-rebuild] Aggregating numbers per work...", flush=True)
        conn.execute(
            """
            WITH work_nums AS (
                SELECT rw.wid AS id,
                       left(string_agg(DISTINCT trim(concat_ws(' ',
                           n.kind, n.norm, n.verbatim,
                           CASE WHEN n.kind = 'mnr' THEN 'mnr' || lpad(n.norm, 5, '0') ELSE NULL END
                       )), ' '), 600) AS nums_txt
                FROM verso_serve.numbers n
                JOIN _rec_work rw ON rw.rid = n.record_id
                GROUP BY rw.wid
            )
            UPDATE verso_serve.works w
            SET search_numbers = coalesce(wn.nums_txt, '')
            FROM work_nums wn
            WHERE w.id = wn.id
            """
        )
        conn.commit()
        print(f"[search-rebuild] Numbers aggregated in {time.monotonic()-t1:.1f}s", flush=True)

        t2 = time.monotonic()
        print("[search-rebuild] Aggregating actors/dealers per work...", flush=True)
        conn.execute(
            """
            WITH work_actors AS (
                SELECT rw.wid AS id,
                       left(string_agg(DISTINCT a.label, ' ; '), 800) AS actors_txt
                FROM verso_serve.event_claims ec
                JOIN _rec_work rw ON rw.rid = ec.record_id
                JOIN verso_serve.event_parties ep ON ep.event_id = ec.event_id
                JOIN verso_serve.actors a ON a.id = ep.actor_id
                WHERE a.label IS NOT NULL AND a.label <> ''
                GROUP BY rw.wid
            )
            UPDATE verso_serve.works w
            SET search_actors = coalesce(wa.actors_txt, '')
            FROM work_actors wa
            WHERE w.id = wa.id
            """
        )
        conn.commit()
        print(f"[search-rebuild] Actors aggregated in {time.monotonic()-t2:.1f}s", flush=True)

        t3 = time.monotonic()
        print("[search-rebuild] Aggregating provenance & OCR excerpts per work...", flush=True)
        conn.execute(
            """
            WITH rec_prov AS (
                SELECT rw.wid,
                       left(string_agg(
                           f->>'label' || ': ' || left(f->>'value', 220),
                           ' | '
                       ), 1200) AS prov_txt
                FROM _rec_work rw
                JOIN verso_serve.records r ON r.id = rw.rid
                CROSS JOIN LATERAL jsonb_array_elements(
                    CASE WHEN jsonb_typeof(r.body->'fields') = 'array' THEN r.body->'fields' ELSE '[]'::jsonb END
                ) AS f
                WHERE lower(coalesce(f->>'label', '')) ~ '(provenance|owner|history|dealer|seller|buyer|claimant|circumstance|ocr|depot|collection|acquisition|restitut|spoliat|entry|notes|description|possessor|marks|credit)'
                  AND length(coalesce(f->>'value', '')) > 1
                GROUP BY rw.wid
            )
            UPDATE verso_serve.works w
            SET search_provenance = coalesce(rp.prov_txt, '')
            FROM rec_prov rp
            WHERE w.id = rp.wid
            """
        )
        conn.commit()
        print(f"[search-rebuild] Provenance & OCR excerpts aggregated in {time.monotonic()-t3:.1f}s", flush=True)

        t4 = time.monotonic()
        print("[search-rebuild] Building folded search_text & weighted search_vec on verso_serve.works...", flush=True)
        conn.execute(
            """
            UPDATE verso_serve.works
            SET search_text = verso_serve.fold_text(
                    concat_ws(' ',
                        id,
                        search_numbers,
                        left(coalesce(title, ''), 300),
                        left(coalesce(artist, ''), 200),
                        left(coalesce(artist_note, ''), 120),
                        left(coalesce(search_actors, ''), 600),
                        left(coalesce(primary_place_name, ''), 120),
                        left(coalesce(held_name, ''), 120),
                        left(coalesce(search_provenance, ''), 1000)
                    )
                ),
                search_vec =
                    setweight(to_tsvector('simple', verso_serve.fold_text(
                        concat_ws(' ', id, search_numbers, left(coalesce(title, ''), 300))
                    )), 'A') ||
                    setweight(to_tsvector('simple', verso_serve.fold_text(
                        concat_ws(' ', left(coalesce(artist, ''), 200), left(coalesce(artist_note, ''), 120),
                                  left(coalesce(search_actors, ''), 600), left(coalesce(primary_place_name, ''), 120),
                                  left(coalesce(held_name, ''), 120))
                    )), 'B') ||
                    setweight(to_tsvector('simple', verso_serve.fold_text(
                        left(coalesce(search_provenance, ''), 1000)
                    )), 'C')
            """
        )
        conn.commit()
        print(f"[search-rebuild] Works vectors built in {time.monotonic()-t4:.1f}s", flush=True)

        t5 = time.monotonic()
        print("[search-rebuild] Creating BM25 + folded trigram + GIN indexes on works/actors/places...", flush=True)
        conn.execute("DROP INDEX IF EXISTS verso_serve.idx_vs_works_bm25")
        conn.execute(
            "CREATE INDEX idx_vs_works_bm25 ON verso_serve.works USING bm25 (search_text) WITH (text_config = 'simple')"
        )
        conn.execute("REINDEX INDEX verso_serve.idx_vs_works_search")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vs_works_title_fold_trgm ON verso_serve.works USING gin (verso_serve.fold_text(left(title, 200)) gin_trgm_ops)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vs_works_artist_fold_trgm ON verso_serve.works USING gin (verso_serve.fold_text(left(artist, 200)) gin_trgm_ops)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vs_actors_label_fold_trgm ON verso_serve.actors USING gin (verso_serve.fold_text(label) gin_trgm_ops)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vs_places_name_fold_trgm ON verso_serve.places USING gin (verso_serve.fold_text(name) gin_trgm_ops)"
        )
        conn.execute("ANALYZE verso_serve.works")
        conn.execute("ANALYZE verso_serve.actors")
        conn.execute("ANALYZE verso_serve.places")
        conn.commit()
        print(f"[search-rebuild] Works/actors/places indexes ready in {time.monotonic()-t5:.1f}s (total {time.monotonic()-t0:.1f}s)", flush=True)


def rebuild_records_search(dsn: str) -> None:
    t0 = time.monotonic()
    with psycopg.connect(dsn) as conn:
        _ensure_columns(conn)
        conn.execute("SET work_mem = '256MB'")
        conn.execute("SET maintenance_work_mem = '1GB'")

        print("[search-rebuild] Populating record snippets & weighted folded search_vec by kind...", flush=True)
        kinds = [r[0] for r in conn.execute("SELECT DISTINCT kind FROM verso_serve.records ORDER BY kind").fetchall()]
        for k in kinds:
            tk = time.monotonic()
            conn.execute(
                """
                WITH rec_prov AS (
                    SELECT r.id,
                           left(string_agg(
                               f->>'label' || ': ' || left(f->>'value', 220),
                               ' | '
                           ), 900) AS prov_txt
                    FROM verso_serve.records r
                    CROSS JOIN LATERAL jsonb_array_elements(
                        CASE WHEN jsonb_typeof(r.body->'fields') = 'array' THEN r.body->'fields' ELSE '[]'::jsonb END
                    ) AS f
                    WHERE r.kind = %s
                      AND lower(coalesce(f->>'label', '')) ~ '(provenance|owner|history|dealer|seller|buyer|claimant|circumstance|ocr|depot|collection|acquisition|restitut|spoliat|entry|notes|description|possessor|marks|credit)'
                      AND length(coalesce(f->>'value', '')) > 1
                    GROUP BY r.id
                ),
                rec_nums AS (
                    SELECT n.record_id AS id,
                           left(string_agg(DISTINCT trim(concat_ws(' ', n.kind, n.norm, n.verbatim)), ' '), 300) AS nums_txt
                    FROM verso_serve.numbers n
                    JOIN verso_serve.records r ON r.id = n.record_id
                    WHERE r.kind = %s
                    GROUP BY n.record_id
                ),
                rec_act AS (
                    SELECT ec.record_id AS id,
                           left(string_agg(DISTINCT a.label, ' ; '), 400) AS act_txt
                    FROM verso_serve.event_claims ec
                    JOIN verso_serve.records r ON r.id = ec.record_id
                    JOIN verso_serve.event_parties ep ON ep.event_id = ec.event_id
                    JOIN verso_serve.actors a ON a.id = ep.actor_id
                    WHERE r.kind = %s AND a.label IS NOT NULL AND a.label <> ''
                    GROUP BY ec.record_id
                )
                UPDATE verso_serve.records r
                SET search_snippet = coalesce(rp.prov_txt, ''),
                    search_vec =
                        setweight(to_tsvector('simple', verso_serve.fold_text(
                            concat_ws(' ', r.id, coalesce(rn.nums_txt, ''), left(coalesce(r.title, ''), 300))
                        )), 'A') ||
                        setweight(to_tsvector('simple', verso_serve.fold_text(
                            concat_ws(' ', left(coalesce(r.artist, ''), 200), coalesce(ra.act_txt, ''),
                                      left(coalesce(r.source->>'name', ''), 120))
                        )), 'B') ||
                        setweight(to_tsvector('simple', verso_serve.fold_text(
                            coalesce(rp.prov_txt, '')
                        )), 'C')
                FROM verso_serve.records r0
                LEFT JOIN rec_prov rp ON rp.id = r0.id
                LEFT JOIN rec_nums rn ON rn.id = r0.id
                LEFT JOIN rec_act ra ON ra.id = r0.id
                WHERE r.id = r0.id AND r0.kind = %s
                """,
                (k, k, k, k),
            )
            conn.commit()
            print(f"  [records:{k}] updated in {time.monotonic()-tk:.1f}s", flush=True)

        t_idx = time.monotonic()
        print("[search-rebuild] Creating folded trigram indexes & ANALYZE on verso_serve.records...", flush=True)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vs_records_title_fold_trgm ON verso_serve.records USING gin (verso_serve.fold_text(left(title, 200)) gin_trgm_ops)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vs_records_artist_fold_trgm ON verso_serve.records USING gin (verso_serve.fold_text(left(artist, 200)) gin_trgm_ops)"
        )
        conn.execute("ANALYZE verso_serve.records")
        conn.commit()
        print(f"[search-rebuild] Records search rebuilt in {time.monotonic()-t0:.1f}s (trigram {time.monotonic()-t_idx:.1f}s)", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild enriched accent-folded BM25/GIN/trigram search indexes.")
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--works-only", action="store_true")
    parser.add_argument("--records-only", action="store_true")
    args = parser.parse_args()
    if not args.records_only:
        rebuild_works_search(args.dsn)
    if not args.works_only:
        rebuild_records_search(args.dsn)


if __name__ == "__main__":
    main()
