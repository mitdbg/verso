#!/usr/bin/env python3
"""Ingest geometrically verified DINOv2 + RootSIFT/MAGSAC cross-museum visual leads
into ``verso_serve.record_links`` (``link_type='visual_candidate'``, ``tier='visual_review'``).

Strictly obeys Tier-0 epistemic invariants:
- Kept unmerged (never fused into ``verso_serve.works``).
- Never stores or exposes raw similarity / cosine scores (only RootSIFT/MAGSAC keypoint inlier counts).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import psycopg


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("jsonl", type=Path)
    ap.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    args = ap.parse_args()

    rows = [json.loads(l) for l in args.jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"Loaded {len(rows)} verified visual leads from {args.jsonl}")
    if not rows:
        return 0
    if not args.dsn:
        print("ERROR: VERSO_PG_DSN not set", file=sys.stderr)
        return 2

    added = 0
    with psycopg.connect(args.dsn) as conn:
        with conn.cursor() as cur:
            for r in rows:
                a_raw, b_raw = str(r["record_a"]), str(r["record_b"])
                if not a_raw or not b_raw or a_raw == b_raw:
                    continue
                inliers = int(r.get("inliers") or 0)
                if inliers < 25:
                    continue
                # Verify both records exist in verso_serve.records
                cur.execute("SELECT count(*) FROM verso_serve.records WHERE id = ANY(%s)", ([a_raw, b_raw],))
                if int(cur.fetchone()[0]) < 2:
                    continue
                a_id, b_id = sorted([a_raw, b_raw])
                lid = f"vislead:om:{hashlib.sha1(f'{a_id}|{b_id}'.encode()).hexdigest()[:16]}"
                why = (
                    f"Multi-vector DINOv2 + {inliers} RootSIFT/MAGSAC geometric keypoints "
                    f"({r.get('kind_a', 'wartime')} <-> {r.get('kind_b', 'open_museum')}) — "
                    "awaiting side-by-side researcher review (kept unmerged)"
                )
                cur.execute(
                    """
                    INSERT INTO verso_serve.record_links
                        (id, a, b, link_type, identifier_kind, identifier_value, tier, disputed, why)
                    VALUES (%s, %s, %s, 'visual_candidate', 'visual_geometry', %s, 'visual_review', FALSE, %s)
                    ON CONFLICT (a, b, link_type, identifier_value) DO NOTHING
                    """,
                    (lid, a_id, b_id, f"inliers:{inliers}", why),
                )
                if cur.rowcount:
                    added += 1
        conn.commit()
    print(f"Inserted {added} new unmerged geometric visual_candidate leads into verso_serve.record_links.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
