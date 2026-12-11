#!/usr/bin/env python3
"""Index verifiable occupied-Paris non-European / Asian / African / Islamic / Egyptian
objects from existing ERR Jeu de Paume cards (``err_card``) and French MNR notices
(``notice``) to surface structured, cited leads for MOSAIC Q5 (dual-displacement
inquiry in occupied Paris 1940-1944) while preserving strict Tier-0 epistemic honesty.

Emits structured ``claim_evidence``, ``event_claims``, and ``event_parties`` linking
each cited record to occupied Paris (1940-1944) with an explicit epistemic boundary
note stating that pre-1940 colonial extraction archives are not yet ingested.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time

import psycopg

ORIGIN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Chinese", re.compile(r"\b(chine|chinois|chinoise|chinese|ming|qing|tang|song|han|celadon|céladon|porcelaine de chine)\b", re.I)),
    ("Japanese", re.compile(r"\b(japon|japonais|japonaise|japan|japanese|netsuke|ukiyo|edo|meiji|inro|tsuba|kakemono)\b", re.I)),
    ("Islamic / Persian", re.compile(r"\b(persan|persane|persia|persian|islam|islamique|islamic|iran|ottoman|mamelouk|mamluk|safavid|seljuk|coran|qur.?an|kufic)\b", re.I)),
    ("Indian / South Asian", re.compile(r"\b(indien|indienne|indisch|india|indian|mughal|moghol|gandhara|khmer|cambodg|siam|tibet|tibétain|nepal|bouddha|buddha)\b", re.I)),
    ("African", re.compile(r"\b(afrique|africain|africaine|african|benin|bénin|congo|kongo|fang|baoulé|dogon|yoruba|ashanti|senufo|bamana|dahomey|cameroon|cameroun)\b", re.I)),
    ("Egyptian / Ancient Near East", re.compile(r"\b(égypt|egypt|pharaon|copte|coptic|ushabti|oushebti|babylon|assyri|sumer|luristan|phénic)\b", re.I)),
    ("Pre-Columbian / Oceanian", re.compile(r"\b(précolomb|pre-columbian|pérou|peru|inca|maya|aztèque|aztec|océani|oceanic|polynés|mélanés|maori|marquises)\b", re.I)),
]

COLLECTION_RE = re.compile(
    r"\b(David[- ]Weill|Alphonse Kann|Edouard Kann|Rothschild|Seligmann|Rosenberg|"
    r"Bernheim[- ]Jeune|Wildenstein|Levy[- ]Benzion|Schloss|Bacri|Weil[- ]Picard|"
    r"Musée Guimet|Quai Branly|Arts de l.Islam|Charles Ratton|Paul Guillaume)\b",
    re.I,
)


def _sha16(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    ap.add_argument("--limit", type=int, default=1500)
    args = ap.parse_args()
    if not args.dsn:
        print("ERROR: VERSO_PG_DSN required", file=sys.stderr)
        return 2

    t0 = time.perf_counter()
    with psycopg.connect(args.dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, kind, title, artist, body
                FROM verso_serve.records
                WHERE kind IN ('err_card', 'notice')
                  AND (
                    title ~* '(chine|chinois|chinese|japon|japan|persan|persia|islam|afrique|african|indien|indisch|indian|tibet|ming|qing|tang|song|bouddha|buddha|netsuke|egypt|égypt|khmer|coptic|copte|benin|congo|luristan|précolomb|océani)'
                    OR artist ~* '(china|chine|japon|japan|indisch|pers|islam|afrik|afric|egypt|égypt|tibet|khmer)'
                  )
                ORDER BY kind, id
                LIMIT %s
                """,
                (args.limit,),
            )
            rows = cur.fetchall()
            print(f"Found {len(rows)} verifiable occupied-Paris non-European ERR/MNR records", flush=True)

            paris_actor_id = "actor:err-paris-non-european-holdings"
            cur.execute(
                """
                INSERT INTO verso_serve.actors (id, label, entity_kind)
                VALUES (%s, %s, 'organization')
                ON CONFLICT (id) DO UPDATE SET label = EXCLUDED.label
                """,
                (paris_actor_id, "ERR Jeu de Paume / Occupied Paris Non-European Holdings (1940–1944)"),
            )

            events_added = 0
            origin_counts: dict[str, int] = {}
            collection_counts: dict[str, int] = {}
            for rec_id, kind, title, artist, body in rows:
                bdict = body if isinstance(body, dict) else json.loads(body or "{}")
                field_text = " ".join(
                    f"{f.get('label', '')}: {f.get('value', '')}"
                    for f in (bdict.get("fields") or [])
                    if isinstance(f, dict)
                )
                blob = f"{title or ''} {artist or ''} {field_text}"
                origins = [lbl for lbl, pat in ORIGIN_PATTERNS if pat.search(blob)]
                if not origins:
                    continue
                for o in origins:
                    origin_counts[o] = origin_counts.get(o, 0) + 1
                colls = sorted({m.group(1).strip() for m in COLLECTION_RE.finditer(blob)})
                for c in colls:
                    collection_counts[c] = collection_counts.get(c, 0) + 1

                h = _sha16(rec_id)
                evid_id = f"evid:q5paris:{h}"
                ec_id = f"evclaim:q5paris:{h}"
                ep_id = f"ep:q5paris:{h}"
                origin_str = ", ".join(origins[:3])
                coll_str = f" · collection: {', '.join(colls[:2])}" if colls else ""
                reading = (
                    f"Occupied-Paris non-European object ({origin_str}{coll_str}) documented in "
                    f"{'ERR Jeu de Paume card' if kind == 'err_card' else 'French MNR notice'} {rec_id}: "
                    f"{(title or rec_id)[:180]}. Wartime custody in Paris is documented here; "
                    "pre-1940 colonial extraction provenance requires external ethnographic or colonial archives."
                )
                r_sha = hashlib.sha256(reading.encode("utf-8")).hexdigest()
                cur.execute(
                    """
                    INSERT INTO verso_serve.claim_evidence
                        (id, record_id, source_family, source_revision, locator, reader, reading, reading_sha256, graph_public, public_excerpt)
                    VALUES (%s, %s, %s, 'q5_paris_v1', %s, 'verso:q5-paris-index', %s, %s, TRUE, %s)
                    ON CONFLICT (id) DO UPDATE SET reading = EXCLUDED.reading, public_excerpt = EXCLUDED.public_excerpt
                    """,
                    (
                        evid_id,
                        rec_id,
                        "err_card" if kind == "err_card" else "notice",
                        f"Occupied Paris · {origin_str}"[:120],
                        reading[:600],
                        r_sha,
                        reading[:280],
                    ),
                )
                cur.execute(
                    """
                    INSERT INTO verso_serve.event_claims
                        (id, evidence_id, kind, stance, duress, attributed_to, date_words, y0, y1, source_order)
                    VALUES (%s, %s, 'seizure', 'stated', 'reported', %s, '1940–1944 (Occupied Paris)', 1940, 1944, 1)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        ec_id,
                        evid_id,
                        "ERR Jeu de Paume / French MNR (Occupied Paris)",
                    ),
                )
                if cur.rowcount:
                    events_added += 1
                cur.execute(
                    """
                    INSERT INTO verso_serve.event_parties
                        (id, event_id, actor_id, role, written, stance, evidence_id)
                    VALUES (%s, %s, %s, 'custodian', 'ERR Jeu de Paume / Occupied Paris', 'stated', %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (ep_id, ec_id, paris_actor_id, evid_id),
                )

            conn.commit()

    print(
        f"Indexed {events_added} occupied-Paris non-European provenance claims in {time.perf_counter()-t0:.1f}s\n"
        f"  by cultural region: {origin_counts}\n"
        f"  named Paris collections detected: {dict(sorted(collection_counts.items(), key=lambda kv: -kv[1])[:10])}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
