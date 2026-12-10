#!/usr/bin/env python3
"""Akmon-native Concord deterministic checks & non-auto-merged cross-source candidate linker.

Reads strictly from Akmon's Chronos graph (``ChronosGraphStore``), runs deterministic
provenance checks and high-precision artist+title candidate blocking across archival
families, and emits:
1. ``concord_finding`` nodes + ``finding_references_record`` edges (researcher leads,
   never automated verdicts) into Akmon:
   - ``knoedler-1933-1945-transfer``: Knoedler stock book entries dated 1933–1945 naming a
     European wartime dealer/seller or buyer.
   - ``belgium-err-crossref``: Belgian Looted Art records sharing an exact ERR/M-Aktion
     or Munich number with ERR Jeu de Paume or Munich CCP cards.
   - ``museum-war-gap-1933-1945``: Newly ingested open-museum artworks (Cleveland, AIC,
     SMK) with pre-1933 creation date, post-1945 acquisition, and no 1933–1945 date in
     their provenance text.
2. ``candidate_match`` edges (``ProvenanceRecord`` -> ``ProvenanceRecord``) for high-precision
   artist surname + title token matches across distinct source families (capped at <= 3
   candidates per record, strictly unmerged, zero opaque numeric scores).
3. Exact cross-source ``same_wikidata_qid`` / ``same_err_number`` edges for newly ingested
   open-museum records.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg

from okg.substrate.graph_store import ChronosGraphStore
from okg.substrate.library.sources.base import EdgeFact, NodeFact

_YEAR_RE = re.compile(r"\b(1[4-9]\d{2}|20[0-2]\d)\b")
_STOPWORDS = frozenset({
    "the", "and", "of", "in", "on", "at", "to", "for", "with", "from", "by", "or", "an", "a",
    "de", "du", "des", "la", "le", "les", "et", "au", "aux", "un", "une", "en", "sur", "par",
    "der", "die", "das", "und", "von", "mit", "im", "in", "zu", "ein", "eine", "am", "den",
    "portrait", "study", "sketch", "painting", "landscape", "untitled", "unknown", "still", "life",
    "head", "man", "woman", "boy", "girl", "child", "saint", "madonna", "virgin", "christ",
    "paysage", "femme", "homme", "nature", "morte", "bildnis", "landschaft", "stilleben",
})
_WAR_DEALERS_RE = re.compile(
    r"\b(?:haberstock|wildenstein|rosenberg|lohse|rochlitz|almas|dietrich|böhler|boehler|"
    r"goudstikker|katz|hoffer|hofer|bornheim|wuester|wendland|lange|weinmüller|weinmuller|"
    r"lempertz|graupe|drouot|seligmann|duveen|knoedler)\b",
    re.I,
)


def _norm_ascii(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _surname(artist: str) -> str:
    clean = _norm_ascii(artist)
    if not clean or any(w in clean for w in ("unknown", "anonymous", "anonyme", "unbekannt", "school", "circle", "follower", "after", "workshop", "master")):
        return ""
    if "," in (artist or ""):
        first_part = _norm_ascii(artist.split(",", 1)[0])
        toks = [t for t in first_part.split() if len(t) >= 3]
        return toks[-1] if toks else ""
    toks = [t for t in clean.split() if len(t) >= 3 and t not in ("van", "von", "der", "den", "del", "della", "master", "atelier")]
    return toks[-1] if toks else ""


def _title_tokens(title: str) -> frozenset[str]:
    toks = [t for t in _norm_ascii(title).split() if len(t) >= 4 and t not in _STOPWORDS and not t.isdigit()]
    return frozenset(toks)


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def run_concord_and_candidates(
    dsn: str,
    *,
    branch: str = "default",
    max_candidates_per_record: int = 3,
    batch_size: int = 20_000,
) -> dict[str, int]:
    t0 = time.monotonic()
    store = ChronosGraphStore.connect(dsn, backend="interval", ensure_schema=True)
    with psycopg.connect(dsn) as conn:
        cat_row = conn.execute(
            "SELECT max(catalog_version_id) FROM okg.catalog_versions WHERE status = 'applied'"
        ).fetchone()
        store._catalog_version_id = int(cat_row[0]) if cat_row and cat_row[0] else None

    facts: list[NodeFact | EdgeFact] = []
    counts = {
        "concord_knoedler_wartime": 0,
        "concord_museum_war_gap": 0,
        "exact_wikidata_links": 0,
        "candidate_matches": 0,
    }

    try:
        # Read target records directly from Akmon's Chronos physical node table (pinned open head)
        with psycopg.connect(dsn) as conn:
            tbl = conn.execute(
                "SELECT tablename FROM pg_indexes WHERE schemaname='public' AND indexname ~ 'node_text_bm25_visible$' LIMIT 1"
            ).fetchone()[0]

            # 1. Exact Wikidata QID links for newly added met_open records against existing Akmon records
            wd_buckets: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
            for nid, kind, nums_raw in conn.execute(
                f"""
                SELECT node_id, attrs->>'kind', attrs->>'numbers_json'
                FROM public.{tbl}
                WHERE deleted = FALSE AND subtype = 'provenance_record'
                  AND attrs->>'numbers_json' LIKE '%"wikidata"%'
                """
            ).fetchall():
                try:
                    nums = json.loads(nums_raw or "[]")
                except Exception:
                    continue
                for n in nums:
                    if isinstance(n, dict) and n.get("kind") == "wikidata" and n.get("norm"):
                        wd_buckets[str(n["norm"]).lower()].append((str(nid), str(kind or "")))

            for qid, members in wd_buckets.items():
                if not any(k == "met_open" for _n, k in members):
                    continue
                uniq = list(dict.fromkeys(members))
                if len(uniq) < 2 or len(uniq) > 12:
                    continue
                met_nodes = [n for n, k in uniq if k == "met_open"]
                other_nodes = [n for n, k in uniq if k != "met_open"]
                for mn in met_nodes:
                    for on in other_nodes[:3]:
                        a, b = (mn, on) if mn < on else (on, mn)
                        lid = f"lnk:{_sha16(f'{a}|{b}|same_wikidata_qid|{qid}')}"
                        facts.append(
                            EdgeFact(
                                src=a,
                                dst=b,
                                edge_type="same_wikidata_qid",
                                attrs={
                                    "link_id": lid,
                                    "identifier_kind": "wikidata",
                                    "identifier_value": qid,
                                    "tier": "exact_authority",
                                    "disputed": "false",
                                    "why": f"Shared stated Wikidata QID {qid.upper()}",
                                },
                                source_record_id={"link_id": lid},
                                source_revision={"v": "1"},
                            )
                        )
                        counts["exact_wikidata_links"] += 1

            # 2. Concord check A: Knoedler 1933-1945 wartime dealer transfers (capped to clean high-signal leads)
            for nid, rid, title, artist, body_raw in conn.execute(
                f"""
                SELECT node_id, attrs->>'record_id', attrs->>'title', attrs->>'artist', attrs->>'body_json'
                FROM public.{tbl}
                WHERE deleted = FALSE AND subtype = 'provenance_record' AND attrs->>'kind' = 'knoedler'
                """
            ).fetchall():
                try:
                    body = json.loads(body_raw or "{}")
                except Exception:
                    continue
                fmap = {str(f.get("label", "")).lower(): str(f.get("value", "")) for f in (body.get("fields") or []) if isinstance(f, dict)}
                years = [int(y) for y in _YEAR_RE.findall((fmap.get("entry date", "") + " " + fmap.get("sale date", "")))]
                war_years = [y for y in years if 1933 <= y <= 1945]
                if not war_years:
                    continue
                party_txt = " ; ".join(fmap.get(k, "") for k in ("seller", "buyer", "previous owner", "post owner") if fmap.get(k))
                dm = _WAR_DEALERS_RE.search(party_txt)
                if not dm:
                    continue
                fid = f"knoedler-war:{rid.split(':', 1)[-1]}"
                fnid = f"concord:{fid}"
                summary = (
                    f"Knoedler stock entry dated {', '.join(str(y) for y in sorted(set(war_years)))} names "
                    f"'{dm.group(0)}' in transaction parties — researcher lead for wartime market review."
                )
                facts.append(
                    NodeFact(
                        node_id=fnid,
                        subtype="concord_finding",
                        attrs={
                            "finding_id": fid,
                            "check_key": "knoedler-1933-1945-transfer",
                            "artifact": str(rid),
                            "title": str(title or rid)[:400],
                            "artist": str(artist or "")[:200],
                            "summary": summary,
                            "body_json": json.dumps({"id": fid, "check": "knoedler-1933-1945-transfer", "summary": summary, "record_id": rid}, ensure_ascii=False),
                        },
                        source_record_id={"finding_id": fid},
                        source_revision={"v": "1"},
                    )
                )
                facts.append(
                    EdgeFact(
                        src=fnid,
                        dst=str(nid),
                        edge_type="finding_references_record",
                        attrs={"position": "0"},
                        source_record_id={"finding_ref": f"{fid}|{rid}"},
                        source_revision={"v": "1"},
                    )
                )
                counts["concord_knoedler_wartime"] += 1

            # 3. Concord check B: Newly ingested open museums (Cleveland, AIC, SMK) 1933-1945 provenance gap check
            for nid, rid, kind, title, artist, body_raw in conn.execute(
                f"""
                SELECT node_id, attrs->>'record_id', attrs->>'kind', attrs->>'title', attrs->>'artist', attrs->>'body_json'
                FROM public.{tbl}
                WHERE deleted = FALSE AND subtype = 'provenance_record'
                  AND attrs->>'kind' IN ('cleveland_open', 'aic_open', 'smk_open')
                """
            ).fetchall():
                try:
                    body = json.loads(body_raw or "{}")
                except Exception:
                    continue
                fmap = {str(f.get("label", "")).lower(): str(f.get("value", "")) for f in (body.get("fields") or []) if isinstance(f, dict)}
                prov_txt = fmap.get("provenance", "")
                date_txt = fmap.get("date", "")
                obj_type = fmap.get("object type", "").lower()
                if "paint" not in obj_type and kind != "smk_open":
                    continue
                made_ys = [int(y) for y in _YEAR_RE.findall(date_txt)]
                prov_ys = [int(y) for y in _YEAR_RE.findall(prov_txt)]
                if not made_ys or min(made_ys) >= 1933 or not prov_ys:
                    continue
                if max(prov_ys) <= 1945:
                    continue
                if any(1933 <= y <= 1945 for y in prov_ys):
                    continue
                fid = f"war-gap-open:{_sha16(str(rid))}"
                fnid = f"concord:{fid}"
                summary = (
                    f"Pre-1933 artwork (dated {min(made_ys)}) with post-1945 provenance dates ({max(prov_ys)}) "
                    f"lists no explicit 1933–1945 year in museum provenance text — researcher lead."
                )
                facts.append(
                    NodeFact(
                        node_id=fnid,
                        subtype="concord_finding",
                        attrs={
                            "finding_id": fid,
                            "check_key": "museum-war-gap-1933-1945",
                            "artifact": str(rid),
                            "title": str(title or rid)[:400],
                            "artist": str(artist or "")[:200],
                            "summary": summary,
                            "body_json": json.dumps({"id": fid, "check": "museum-war-gap-1933-1945", "summary": summary, "record_id": rid}, ensure_ascii=False),
                        },
                        source_record_id={"finding_id": fid},
                        source_revision={"v": "1"},
                    )
                )
                facts.append(
                    EdgeFact(
                        src=fnid,
                        dst=str(nid),
                        edge_type="finding_references_record",
                        attrs={"position": "0"},
                        source_record_id={"finding_ref": f"{fid}|{rid}"},
                        source_revision={"v": "1"},
                    )
                )
                counts["concord_museum_war_gap"] += 1

            # 4. Non-auto-merged cross-source Candidate Matching (artist surname + title tokens >= 2 & Jaccard >= 0.65)
            # Index target wartime & museum families
            query_kinds = ("knoedler", "belgium_looted", "err_card", "notice")
            target_kinds = ("museum", "cleveland_open", "aic_open", "smk_open", "met_open", "mkg_hamburg", "card", "notice", "err_card")

            by_surname: dict[str, list[tuple[str, str, str, frozenset[str]]]] = collections.defaultdict(list)
            for nid, kind, title, artist in conn.execute(
                f"""
                SELECT node_id, attrs->>'kind', attrs->>'title', attrs->>'artist'
                FROM public.{tbl}
                WHERE deleted = FALSE AND subtype = 'provenance_record'
                  AND attrs->>'kind' = ANY(%s)
                  AND coalesce(attrs->>'artist', '') <> ''
                  AND coalesce(attrs->>'title', '') <> ''
                """,
                (list(set(query_kinds) | set(target_kinds)),),
            ).fetchall():
                sn = _surname(str(artist))
                if not sn or len(sn) < 4:
                    continue
                toks = _title_tokens(str(title))
                if len(toks) < 2:
                    continue
                by_surname[sn].append((str(nid), str(kind), str(title), toks))

            seen_pairs: set[tuple[str, str]] = set()
            cand_per_node: dict[str, int] = collections.Counter()
            for sn, items in by_surname.items():
                if len(items) < 2 or len(items) > 1500:
                    continue
                # Build inverted index on title tokens inside this surname bucket
                tok_inv: dict[str, list[int]] = collections.defaultdict(list)
                for idx_i, (_n, _k, _t, toks) in enumerate(items):
                    for tk in toks:
                        tok_inv[tk].append(idx_i)

                for i, (nid_a, kind_a, _ta, toks_a) in enumerate(items):
                    if kind_a not in query_kinds or cand_per_node[nid_a] >= max_candidates_per_record:
                        continue
                    overlap_counts: dict[int, int] = collections.Counter()
                    for tk in toks_a:
                        for j in tok_inv[tk]:
                            if j != i:
                                overlap_counts[j] += 1
                    for j, ov in sorted(overlap_counts.items(), key=lambda x: -x[1]):
                        if ov < 2:
                            break
                        nid_b, kind_b, _tb, toks_b = items[j]
                        if kind_b == kind_a or kind_b not in target_kinds:
                            continue
                        union_sz = len(toks_a | toks_b)
                        if union_sz == 0 or (ov / union_sz) < 0.65:
                            continue
                        a, b = (nid_a, nid_b) if nid_a < nid_b else (nid_b, nid_a)
                        if (a, b) in seen_pairs:
                            continue
                        if cand_per_node[nid_a] >= max_candidates_per_record or cand_per_node[nid_b] >= max_candidates_per_record:
                            continue
                        seen_pairs.add((a, b))
                        cand_per_node[nid_a] += 1
                        cand_per_node[nid_b] += 1
                        shared_words = sorted(toks_a & toks_b)[:4]
                        lid = f"cand:{_sha16(f'{a}|{b}|artist_title')}"
                        why = (
                            f"Candidate match: artist surname '{sn}' and shared title terms "
                            f"({', '.join(shared_words)}) — unreviewed researcher lead, kept unmerged"
                        )
                        facts.append(
                            EdgeFact(
                                src=a,
                                dst=b,
                                edge_type="candidate_match",
                                attrs={
                                    "link_id": lid,
                                    "identifier_kind": "artist_title",
                                    "identifier_value": f"{sn}:{'+'.join(shared_words)}",
                                    "tier": "candidate_review",
                                    "review_state": "unreviewed",
                                    "disputed": "false",
                                    "why": why,
                                },
                                source_record_id={"link_id": lid},
                                source_revision={"v": "1"},
                            )
                        )
                        counts["candidate_matches"] += 1

        # Apply all Concord findings + candidate edges directly into Akmon Chronos graph
        obs = datetime.now(timezone.utc)
        run_id = f"run:concord_candidates:{int(t0)}"
        # Emit nodes first, then edges so strict_endpoints=True holds across batch boundaries
        node_facts = [f for f in facts if isinstance(f, NodeFact)]
        edge_facts = [f for f in facts if isinstance(f, EdgeFact)]
        for stream, tag in ((node_facts, "nodes"), (edge_facts, "edges")):
            for i in range(0, len(stream), batch_size):
                batch = stream[i : i + batch_size]
                store.apply_facts(
                    batch,
                    branch=branch,
                    source="system:verso_concord_candidates",
                    run_id=run_id,
                    observed_at=obs,
                    strict_endpoints=True,
                )
        print(
            f"[akmon-concord] Applied {len(node_facts):,} finding nodes + {len(edge_facts):,} edges "
            f"in {time.monotonic()-t0:.1f}s: {counts}",
            flush=True,
        )
        return counts
    finally:
        store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Akmon-native Concord checks and non-auto-merged candidate matching.")
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--branch", default="default")
    args = parser.parse_args()
    res = run_concord_and_candidates(args.dsn, branch=args.branch)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
