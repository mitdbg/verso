#!/usr/bin/env python3
"""Akmon Entity-Resolution Over-Clustering Audit & Safe Cluster-Splitting Pass.

Fixes identifier collisions in Akmon's Chronos graph where ambiguous wartime numbers
(e.g., space-split NARA card captions like ``Card 10 690`` parsed as Munich ``10``, or
reused Munich/Linz numbers across completely different objects) fused unrelated works
into one multi-record ``ProvenanceWork`` cluster (e.g. ``notice:MNR00380`` fusing
*L'Adoration des Mages*, Natoire's *La Pêche*, Lemoyne's *Bust of Louis XV*, and a
Göring Italian bench).

Policy:
  - Never silently delete archival links. Every detected collision is marked
    ``disputed = "true"`` on the canonical Akmon edge with an explicit, auditable
    ``why`` explanation so researchers can still inspect why two records were separated.
  - Rebuild ``ProvenanceWork`` connected components strictly over non-disputed edges,
    preserving every singleton or cleanly split sub-cluster as its own work in both
    Akmon (``okg.graph_nodes`` / ``okg.graph_edges``) and ``verso_serve.works``.
"""
from __future__ import annotations

import argparse
import collections
import difflib
import hashlib
import json
import re
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any, Mapping

_ANON_ARTIST_TOKENS = frozenset({
    "unknown", "unbekannt", "anonyme", "anonymous", "anon", "inconnu", "inconnue",
    "master", "meister", "maitre", "school", "schule", "ecole", "circle", "kreis",
    "follower", "nachfolger", "workshop", "werkstatt", "atelier", "manner", "art",
    "after", "nach", "style", "copy", "kopie", "attributed", "zugeschrieben",
    "italian", "italienisch", "french", "franzosisch", "german", "deutsch",
    "dutch", "hollandisch", "niederlandisch", "flemish", "flamisch", "spanish",
    "spanisch", "english", "englisch", "austrian", "osterreichisch", "swiss",
    "american", "russian", "mittelamerika", "mexiko", "china", "japan", "orient",
    "century", "jhrdt", "jh", "siecle", "s", "c", "ca", "circa",
})

_OBJ_CAT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "furniture",
        re.compile(
            r"\b(?:bench|sitzbank|bank\b|chair|stuhl|sessel|armchair|fauteuil|table|tisch|"
            r"cupboard|schrank|cabinet|kommode|commode|chest|truhe|desk|sekretar|bed\b|bett|"
            r"sofa|settee|canape|sideboard|buffet|wardrobe|mirror\s+frame|panel\s+from\s+a\s+cupboard)\b",
            re.I,
        ),
    ),
    (
        "sculpture",
        re.compile(
            r"\b(?:bust\b|buste|buste\b|statue|statuette|sculpture|skulptur|figurine|relief|"
            r"plaque\b|bronze\s+figure|marble\s+figure|terracotta|terrakotta|carving|crucifix|"
            r"ivory\s+figure|elfenbein)\b",
            re.I,
        ),
    ),
    (
        "ceramic_shard",
        re.compile(
            r"\b(?:scherbe|vase\b|bowl\b|schale\b|plate\b|teller|dish\b|porcelain|porzellan|"
            r"faience|fayence|majolica|maiolica|stoneware|steinzeug|earthenware|ceramic|keramik|"
            r"jug\b|krug|pitcher|urn\b|teapot|cup\b|saucer)\b",
            re.I,
        ),
    ),
    (
        "textile",
        re.compile(
            r"\b(?:tapestry|tapisserie|teppich|carpet|rug\b|gobelin|embroidery|stickerei|"
            r"lace\b|brocade|velvet|silk\s+panel|textile|textil|curtain)\b",
            re.I,
        ),
    ),
    (
        "silver_metal",
        re.compile(
            r"\b(?:candlestick|leuchter|candelabra|chalice|kelch|goblet|becher|tankard|"
            r"silver\s+box|snuffbox|tabatiere|clock\b|uhr\b|watch\b|coin\b|medal\b|medaille|"
            r"sword|armor|armour|helmet|chandeliers?)\b",
            re.I,
        ),
    ),
    (
        "book_ms",
        re.compile(
            r"\b(?:book\b|buch\b|manuscript|handschrift|incunabula|bible\b|missal|psalter|"
            r"atlas\b|folio\s+volume|codex)\b",
            re.I,
        ),
    ),
    (
        "painting",
        re.compile(
            r"\b(?:painting|gemalde|peinture|oil\s+on|ol\s+auf|huile\s+sur|canvas|leinwand|"
            r"toile|tempera|pastel|gouache|watercolor|aquarell|altarpiece|altarbild|"
            r"portrait|bildnis|landscape|landschaft|paysage|still\s+life|stilleben|nature\s+morte|"
            r"adoration|madonna|crucifixion|annunciation|nativity|peche|fischzug|fishing)\b",
            re.I,
        ),
    ),
)

_INCOMPATIBLE_CAT_PAIRS: frozenset[frozenset[str]] = frozenset({
    frozenset({"painting", "furniture"}),
    frozenset({"painting", "sculpture"}),
    frozenset({"painting", "ceramic_shard"}),
    frozenset({"painting", "textile"}),
    frozenset({"painting", "silver_metal"}),
    frozenset({"painting", "book_ms"}),
    frozenset({"furniture", "sculpture"}),
    frozenset({"furniture", "ceramic_shard"}),
    frozenset({"sculpture", "ceramic_shard"}),
    frozenset({"sculpture", "textile"}),
    frozenset({"furniture", "book_ms"}),
})

_LINK_TYPES = (
    "same_munich_number",
    "same_linz_number",
    "same_mnr_number",
    "same_err_number",
    "same_goering_number",
    "same_nk_number",
    "same_wikidata_qid",
)

PRIMARY_ORDER = {
    "notice": 0, "museum": 1, "card": 2, "err_card": 2, "dhm_linz": 2,
    "goering_record": 3, "ruling": 3, "commission_ruling": 3, "report": 3,
    "belgium_looted": 3, "diplomatie_209sup": 3, "lostart_report": 4, "heidelberg_sale": 4,
    "knoedler": 4, "agorha_rothschild": 4, "agorha_rama": 4, "agorha_asian_art": 4,
    "museum_open": 5, "mkg_hamburg": 5, "pinakothek_bstgs": 5,
    "met_open": 5, "cleveland_open": 5, "aic_open": 5, "smk_open": 5,
    "wikidata": 6, "ledger": 7, "photo": 8, "sale": 9, "sale_lot": 10,
}


def norm_ascii(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def extract_artist_tokens(artist: str) -> set[str]:
    """Return meaningful artist name tokens (empty if anonymous / school / nationality only)."""
    clean = norm_ascii(artist)
    if not clean:
        return set()
    # Reject explicit school / workshop / circle / after attributions from hard conflict checks
    if re.search(r"\b(?:unknown|unbekannt|anonyme|anonymous|school|schule|ecole|circle|kreis|follower|workshop|atelier|manner|after|copy|style)\b", clean):
        return set()
    toks = [
        t for t in clean.split()
        if len(t) >= 3 and not t.isdigit() and t not in _ANON_ARTIST_TOKENS
        and t not in {"van", "von", "der", "den", "del", "della", "des", "les", "the", "and", "und", "mit"}
    ]
    return set(toks)


def extract_primary_surname(artist: str) -> str:
    clean_raw = artist or ""
    if not extract_artist_tokens(clean_raw):
        return ""
    if "," in clean_raw:
        head = norm_ascii(clean_raw.split(",", 1)[0])
        toks = [t for t in head.split() if len(t) >= 3 and t not in _ANON_ARTIST_TOKENS]
        if toks:
            return toks[-1]
    toks = [
        t for t in norm_ascii(clean_raw).split()
        if len(t) >= 3 and not t.isdigit() and t not in _ANON_ARTIST_TOKENS
        and t not in {"van", "von", "der", "den", "del", "della", "des"}
    ]
    return toks[-1] if toks else ""


def artists_conflict(artist_a: str, artist_b: str) -> bool:
    """Return True only when both records name specific, clearly distinct artists."""
    toks_a = extract_artist_tokens(artist_a)
    toks_b = extract_artist_tokens(artist_b)
    if not toks_a or not toks_b:
        return False
    if toks_a & toks_b:
        return False
    # Allow phonetic / spelling variants (e.g. Cranach/Kranach, Bruegel/Breughel, Rembrandt/Rembrant)
    for ta in toks_a:
        for tb in toks_b:
            if len(ta) >= 4 and len(tb) >= 4:
                if ta.startswith(tb[:4]) or tb.startswith(ta[:4]):
                    return False
                if difflib.SequenceMatcher(None, ta, tb).ratio() >= 0.72:
                    return False
    return True


def classify_object_category(title: str, kind: str = "", fields_text: str = "") -> str:
    blob = f"{title} {fields_text}".strip()
    if not blob:
        return ""
    # Check specific non-painting categories first when title explicitly names furniture/sculpture/shard
    title_norm = norm_ascii(title)
    for cat, pat in _OBJ_CAT_PATTERNS:
        if cat != "painting" and pat.search(title_norm):
            return cat
    if _OBJ_CAT_PATTERNS[-1][1].search(norm_ascii(blob)):
        return "painting"
    for cat, pat in _OBJ_CAT_PATTERNS:
        if pat.search(norm_ascii(blob)):
            return cat
    return ""


def categories_conflict(cat_a: str, cat_b: str) -> bool:
    if not cat_a or not cat_b or cat_a == cat_b:
        return False
    return frozenset({cat_a, cat_b}) in _INCOMPATIBLE_CAT_PAIRS


def is_split_digit_munich_collision(
    identifier_value: str,
    rec_a_nums: list[dict[str, Any]],
    rec_b_nums: list[dict[str, Any]],
    rec_a_caption: str = "",
    rec_b_caption: str = "",
) -> bool:
    """Detect NARA space-split Munich numbers like ``Card 10 690`` parsed as ``10``."""
    iv = (identifier_value or "").strip()
    if not iv.isdigit() or len(iv) > 2:
        return False
    # Check if either record has a >=4-digit Munich number starting with iv AND caption shows "<iv> <rest>"
    for nums, cap in ((rec_a_nums, rec_a_caption), (rec_b_nums, rec_b_caption)):
        mun_vals = [str(n.get("norm") or "").strip() for n in nums if n.get("kind") == "munich"]
        for mv in mun_vals:
            if len(mv) >= 4 and mv.startswith(iv) and mv != iv:
                rest = mv[len(iv) :]
                if re.search(rf"\b{re.escape(iv)}\s+{re.escape(rest)}\b", cap or ""):
                    return True
                # Even without caption, one card carrying both "10" and "10690" is an OCR/caption split
                if iv in mun_vals and mv in mun_vals:
                    return True
    return False


def evaluate_edge_collision(
    edge_type: str,
    identifier_value: str,
    rec_a: Mapping[str, Any],
    rec_b: Mapping[str, Any],
) -> str | None:
    """Return a human-readable dispute reason if two linked records collide, else None."""
    # Exact stated Wikidata QID links on identical QIDs are curated authority links; keep unless extreme object conflict
    if edge_type == "same_munich_number":
        if is_split_digit_munich_collision(
            identifier_value,
            rec_a.get("numbers") or [],
            rec_b.get("numbers") or [],
            rec_a.get("caption") or "",
            rec_b.get("caption") or "",
        ):
            return (
                f"Disputed Munich number {identifier_value}: split-digit prefix from a compound "
                f"card number — kept unmerged for researcher review"
            )

    # Check artist conflict (skip photo records which have empty artist)
    art_a = str(rec_a.get("artist") or "").strip()
    art_b = str(rec_b.get("artist") or "").strip()
    if edge_type != "same_wikidata_qid" and artists_conflict(art_a, art_b):
        return (
            f"Disputed {edge_type.replace('_', ' ')} ({identifier_value}): records name distinct "
            f"artists ({art_a[:40]} vs. {art_b[:40]}) — kept unmerged for researcher review"
        )

    # Check incompatible unique catalog identities (e.g. MNR 380 vs MNR 897, or two distinct Wikidata QIDs / NK numbers,
    # or two distinct >=3-digit Munich CCP numbers bridged only by a Linz number)
    uniq_kinds = ("mnr", "nk", "wikidata", "munich") if edge_type == "same_linz_number" else ("mnr", "nk", "wikidata")
    for uniq_kind in uniq_kinds:
        vals_a = {
            str(n.get("norm") or "").strip().lower()
            for n in (rec_a.get("numbers") or [])
            if n.get("kind") == uniq_kind and n.get("norm") and (uniq_kind != "munich" or len(str(n.get("norm"))) >= 3)
        }
        vals_b = {
            str(n.get("norm") or "").strip().lower()
            for n in (rec_b.get("numbers") or [])
            if n.get("kind") == uniq_kind and n.get("norm") and (uniq_kind != "munich" or len(str(n.get("norm"))) >= 3)
        }
        # Also infer MNR/Wikidata directly from record_id if present
        id_a, id_b = str(rec_a.get("id") or ""), str(rec_b.get("id") or "")
        if uniq_kind == "mnr":
            for rid_s, sset in ((id_a, vals_a), (id_b, vals_b)):
                m_mnr = re.match(r"^notice:MNR0*(\d+)$", rid_s, re.I)
                if m_mnr:
                    sset.add(m_mnr.group(1))
        elif uniq_kind == "wikidata":
            for rid_s, sset in ((id_a, vals_a), (id_b, vals_b)):
                m_wd = re.match(r"^wikidata:(Q\d+)$", rid_s, re.I)
                if m_wd:
                    sset.add(m_wd.group(1).lower())
        if vals_a and vals_b and not (vals_a & vals_b):
            return (
                f"Disputed {edge_type.replace('_', ' ')} ({identifier_value}): records carry distinct "
                f"{uniq_kind.upper()} catalog IDs ({sorted(vals_a)[0]} vs. {sorted(vals_b)[0]}) — kept unmerged for researcher review"
            )

    # Check incompatible object categories (e.g. Painting vs. Bench/Cupboard/Bust/Shard)
    cat_a = str(rec_a.get("obj_cat") or "")
    cat_b = str(rec_b.get("obj_cat") or "")
    if categories_conflict(cat_a, cat_b):
        return (
            f"Disputed {edge_type.replace('_', ' ')} ({identifier_value}): incompatible object "
            f"categories ({cat_a} vs. {cat_b}) — kept unmerged for researcher review"
        )

    return None


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def run_entity_resolution_fix(
    dsn: str,
    *,
    branch: str = "default",
    dry_run: bool = False,
    batch_size: int = 10_000,
) -> dict[str, Any]:
    import psycopg
    from okg.substrate.graph_store import ChronosGraphStore
    from okg.substrate.library.sources.base import EdgeFact, NodeFact

    t0 = time.monotonic()
    store = ChronosGraphStore.connect(dsn, backend="interval", ensure_schema=False)
    with psycopg.connect(dsn) as conn:
        cat_row = conn.execute(
            "SELECT max(catalog_version_id) FROM okg.catalog_versions WHERE status = 'applied'"
        ).fetchone()
        store._catalog_version_id = int(cat_row[0]) if cat_row and cat_row[0] else None

    try:
        with psycopg.connect(dsn) as conn:
            # 1. Load all non-disputed identifier links from verso_serve.record_links
            links = conn.execute(
                """
                SELECT id, a, b, link_type, identifier_kind, identifier_value, tier, disputed, why
                FROM verso_serve.record_links
                WHERE link_type = ANY(%s)
                """,
                (list(_LINK_TYPES),),
            ).fetchall()

            touched_rids: set[str] = set()
            for row in links:
                touched_rids.add(str(row[1]))
                touched_rids.add(str(row[2]))

            # Load metadata for all linked records
            rec_meta: dict[str, dict[str, Any]] = {}
            rec_list = list(touched_rids)
            for start in range(0, len(rec_list), 20_000):
                chunk = rec_list[start : start + 20_000]
                for rid, kind, klabel, title, artist, thumb, has_img, pic, body in conn.execute(
                    """
                    SELECT id, kind, kind_label, title, artist, thumb, has_image, picture_file, body
                    FROM verso_serve.records WHERE id = ANY(%s)
                    """,
                    (chunk,),
                ).fetchall():
                    caption = ""
                    if isinstance(thumb, dict):
                        caption = str(thumb.get("caption") or "")
                    fields_txt = ""
                    nums: list[dict[str, Any]] = []
                    if isinstance(body, dict):
                        nums = [n for n in (body.get("numbers") or []) if isinstance(n, dict)]
                        flds = body.get("fields") or []
                        fields_txt = " ".join(
                            str(f.get("value") or "")
                            for f in flds
                            if isinstance(f, dict) and str(f.get("label") or "").lower() in {"object", "object type", "medium", "materials", "classification", "category", "genre", "nature"}
                        )
                    rec_meta[str(rid)] = {
                        "id": str(rid),
                        "kind": str(kind or ""),
                        "kind_label": str(klabel or kind or ""),
                        "title": str(title or rid),
                        "artist": str(artist or ""),
                        "caption": caption,
                        "numbers": nums,
                        "has_image": bool(has_img),
                        "picture_file": str(pic or ""),
                        "obj_cat": classify_object_category(str(title or ""), str(kind or ""), fields_txt),
                    }

            # Evaluate every currently non-disputed edge for collision
            newly_disputed: list[tuple[str, str, str, str, str, str, str, str]] = []
            # Also track all clean (non-disputed) edges for component splitting
            clean_adj: dict[str, set[str]] = collections.defaultdict(set)
            reason_counts: collections.Counter[str] = collections.Counter()
            for lid, a, b, ltype, ikind, ival, tier, disputed, why in links:
                a_s, b_s = str(a), str(b)
                if disputed:
                    continue
                ra, rb = rec_meta.get(a_s), rec_meta.get(b_s)
                if ra and rb:
                    reason = evaluate_edge_collision(str(ltype), str(ival or ""), ra, rb)
                    if reason:
                        newly_disputed.append((str(lid), a_s, b_s, str(ltype), str(ikind or ""), str(ival or ""), str(tier or ""), reason))
                        if "split-digit" in reason:
                            reason_counts["split_digit_munich"] += 1
                        elif "distinct artists" in reason:
                            reason_counts["distinct_artists"] += 1
                        elif "catalog IDs" in reason:
                            reason_counts["distinct_catalog_ids"] += 1
                        else:
                            reason_counts["incompatible_object_category"] += 1
                        continue
                clean_adj[a_s].add(b_s)
                clean_adj[b_s].add(a_s)

            # Include confirmed archival twins in clean_adj
            for a, b in conn.execute("SELECT a, b FROM verso_serve.joins WHERE kind = 'twin'").fetchall():
                a_s, b_s = str(a), str(b)
                clean_adj[a_s].add(b_s)
                clean_adj[b_s].add(a_s)

            # Find all currently existing multi-record works whose member set is now split by newly_disputed edges
            disputed_rids = {row[1] for row in newly_disputed} | {row[2] for row in newly_disputed}
            affected_works = conn.execute(
                """
                SELECT id, record_ids, title, artist, primary_kind, kind_label,
                       place_ids, place_kinds, primary_place_id, primary_place_name,
                       held_now, held_id, held_name, min_year, max_year,
                       has_image, picture_file, has_differs, differs_checks, refs
                FROM verso_serve.works
                WHERE array_length(record_ids, 1) > 1
                  AND record_ids && %s::text[]
                """,
                (list(disputed_rids),),
            ).fetchall()

            # Ensure rec_meta has every record in affected_works
            extra_rids = [
                str(rid) for w in affected_works for rid in (w[1] or []) if str(rid) not in rec_meta
            ]
            if extra_rids:
                for rid, kind, klabel, title, artist, has_img, pic, body in conn.execute(
                    "SELECT id, kind, kind_label, title, artist, has_image, picture_file, body FROM verso_serve.records WHERE id = ANY(%s)",
                    (extra_rids,),
                ).fetchall():
                    rec_meta[str(rid)] = {
                        "id": str(rid), "kind": str(kind or ""), "kind_label": str(klabel or kind or ""),
                        "title": str(title or rid), "artist": str(artist or ""), "has_image": bool(has_img),
                        "picture_file": str(pic or ""), "numbers": (body.get("numbers") or []) if isinstance(body, dict) else [],
                    }

            # Recompute connected components INSIDE each affected work using only clean_adj
            split_works_removed: list[str] = []
            new_work_rows: list[dict[str, Any]] = []
            for w in affected_works:
                old_wid = str(w[0])
                members = [str(r) for r in (w[1] or [])]
                member_set = set(members)
                visited: set[str] = set()
                comps: list[list[str]] = []
                for m in members:
                    if m in visited:
                        continue
                    comp: list[str] = []
                    q = collections.deque([m])
                    visited.add(m)
                    while q:
                        cur = q.popleft()
                        comp.append(cur)
                        for nb in clean_adj.get(cur, ()):
                            if nb in member_set and nb not in visited:
                                visited.add(nb)
                                q.append(nb)
                    comps.append(comp)

                if len(comps) <= 1:
                    continue
                split_works_removed.append(old_wid)
                for comp in comps:
                    # Pick primary record by PRIMARY_ORDER
                    comp_sorted = sorted(
                        comp,
                        key=lambda r: (
                            PRIMARY_ORDER.get(rec_meta.get(r, {}).get("kind", ""), 99),
                            0 if rec_meta.get(r, {}).get("has_image") else 1,
                            r,
                        ),
                    )
                    p_rid = comp_sorted[0]
                    pm = rec_meta.get(p_rid, {"title": p_rid, "artist": "", "kind": "", "kind_label": "", "has_image": False, "picture_file": ""})
                    # Best image across component (prefer color museum/wikidata painting over B&W card)
                    best_pic = ""
                    for cand_r in sorted(
                        comp_sorted,
                        key=lambda r: (
                            0 if rec_meta.get(r, {}).get("kind") in ("museum", "museum_open", "wikidata", "wikidata_entry") else 1 if rec_meta.get(r, {}).get("kind") == "photo" else 2,
                            r,
                        ),
                    ):
                        pf = rec_meta.get(cand_r, {}).get("picture_file") or ""
                        if pf:
                            best_pic = pf
                            break
                    best_artist = pm.get("artist") or next((rec_meta.get(r, {}).get("artist", "") for r in comp_sorted if rec_meta.get(r, {}).get("artist")), "")
                    src_kinds = sorted({rec_meta.get(r, {}).get("kind", "") for r in comp_sorted if rec_meta.get(r, {}).get("kind")})
                    refs = []
                    seen_ref: set[tuple[str, str]] = set()
                    for r in comp_sorted:
                        for n in rec_meta.get(r, {}).get("numbers") or []:
                            if isinstance(n, dict) and n.get("kind") and n.get("norm"):
                                rk = (str(n["kind"]), str(n["norm"]))
                                if rk not in seen_ref:
                                    seen_ref.add(rk)
                                    refs.append({"kind": rk[0], "norm": rk[1], "verbatim": str(n.get("verbatim") or rk[1])})
                    new_work_rows.append({
                        "id": p_rid,
                        "is_work": True,
                        "title": pm.get("title") or p_rid,
                        "artist": best_artist,
                        "artist_note": "",
                        "primary_kind": pm.get("kind") or "",
                        "kind_label": pm.get("kind_label") or pm.get("kind") or "",
                        "record_ids": comp_sorted,
                        "source_kinds": src_kinds,
                        "place_ids": list(w[6] or []) if p_rid == old_wid else [],
                        "place_kinds": list(w[7] or []) if p_rid == old_wid else [],
                        "primary_place_id": str(w[8] or "") if p_rid == old_wid else "",
                        "primary_place_name": str(w[9] or "") if p_rid == old_wid else "",
                        "held_now": bool(w[10]) if p_rid == old_wid else False,
                        "held_id": str(w[11] or "") if p_rid == old_wid else "",
                        "held_name": str(w[12] or "") if p_rid == old_wid else "",
                        "min_year": w[13] if p_rid == old_wid else None,
                        "max_year": w[14] if p_rid == old_wid else None,
                        "has_image": bool(best_pic),
                        "picture_file": best_pic,
                        "has_differs": False,
                        "differs_checks": [],
                        "refs": refs,
                    })

        summary = {
            "total_links_checked": len(links),
            "newly_disputed_edges": len(newly_disputed),
            "dispute_reasons": dict(reason_counts),
            "overclustered_works_split": len(split_works_removed),
            "clean_works_created": len(new_work_rows),
            "dry_run": dry_run,
            "elapsed_s": round(time.monotonic() - t0, 2),
        }
        print("[er-fix] Analysis:", json.dumps(summary, indent=2), flush=True)

        if dry_run:
            return summary

        # 2. Apply disputed edge updates + rebuilt clean ProvenanceWork nodes into Akmon Chronos graph
        obs = datetime.now(timezone.utc)
        run_id = f"run:er_fix:{int(time.time())}"
        akmon_facts: list[NodeFact | EdgeFact] = []

        for lid, a_s, b_s, ltype, ikind, ival, tier, reason in newly_disputed:
            akmon_facts.append(
                EdgeFact(
                    src=f"provrec:{a_s}",
                    dst=f"provrec:{b_s}",
                    edge_type=ltype,
                    attrs={
                        "link_id": lid,
                        "identifier_kind": ikind,
                        "identifier_value": ival,
                        "tier": tier or "exact_wartime_number",
                        "disputed": "true",
                        "why": reason,
                    },
                    source_record_id={"link_id": lid},
                    source_revision={"v": "er_fix_v1"},
                )
            )

        for nw in new_work_rows:
            wid = nw["id"]
            wnid = f"provwork:{wid}"
            akmon_facts.append(
                NodeFact(
                    node_id=wnid,
                    subtype="provenance_work",
                    attrs={
                        "work_id": wid,
                        "is_work": "true",
                        "title": str(nw["title"])[:500],
                        "artist": str(nw["artist"])[:300],
                        "artist_note": "",
                        "primary_kind": nw["primary_kind"],
                        "kind_label": nw["kind_label"],
                        "record_ids_json": json.dumps(nw["record_ids"], ensure_ascii=False),
                        "source_kinds_json": json.dumps(nw["source_kinds"], ensure_ascii=False),
                        "place_ids_json": json.dumps(nw["place_ids"], ensure_ascii=False),
                        "place_kinds_json": json.dumps(nw["place_kinds"], ensure_ascii=False),
                        "primary_place_id": nw["primary_place_id"],
                        "primary_place_name": nw["primary_place_name"],
                        "held_now": "true" if nw["held_now"] else "false",
                        "held_id": nw["held_id"],
                        "held_name": nw["held_name"],
                        "min_year": str(nw["min_year"]) if nw["min_year"] is not None else "",
                        "max_year": str(nw["max_year"]) if nw["max_year"] is not None else "",
                        "has_image": "true" if nw["has_image"] else "false",
                        "picture_file": nw["picture_file"],
                        "has_differs": "false",
                        "differs_checks_json": "[]",
                        "refs_json": json.dumps(nw["refs"], ensure_ascii=False),
                    },
                    source_record_id={"work_id": wid},
                    source_revision={"v": "er_fix_v1"},
                )
            )
            for mid in nw["record_ids"]:
                akmon_facts.append(
                    EdgeFact(
                        src=wnid,
                        dst=f"provrec:{mid}",
                        edge_type="work_includes_record",
                        attrs={"primary": "true" if mid == wid else "false"},
                        source_record_id={"work_member": f"{wid}|{mid}"},
                        source_revision={"v": "er_fix_v1"},
                    )
                )

        for start in range(0, len(akmon_facts), batch_size):
            batch = akmon_facts[start : start + batch_size]
            store.apply_facts(
                batch,
                branch=branch,
                source="system:verso_er_fix",
                run_id=run_id,
                observed_at=obs,
                strict_endpoints=False,
            )

        # 3. Synchronize the split clusters and disputed links into verso_serve immediately
        with psycopg.connect(dsn, autocommit=False) as pg:
            with pg.cursor() as cur:
                if newly_disputed:
                    cur.executemany(
                        "UPDATE verso_serve.record_links SET disputed = TRUE, why = %s WHERE id = %s",
                        [(row[7], row[0]) for row in newly_disputed],
                    )
                if split_works_removed:
                    cur.execute("DELETE FROM verso_serve.works WHERE id = ANY(%s)", (split_works_removed,))
                has_search_text = bool(
                    cur.execute(
                        "SELECT 1 FROM information_schema.columns WHERE table_schema='verso_serve' AND table_name='works' AND column_name='search_text'"
                    ).fetchone()
                )
                for nw in new_work_rows:
                    stxt = " ".join(x for x in (nw["title"], nw["artist"], nw["primary_place_name"], nw["held_name"], nw["id"]) if x).strip()[:4000]
                    if has_search_text:
                        cur.execute(
                            """
                            INSERT INTO verso_serve.works (
                                id, is_work, title, artist, artist_note, primary_kind, kind_label,
                                record_ids, source_kinds, place_ids, place_kinds, primary_place_id,
                                primary_place_name, held_now, held_id, held_name, min_year, max_year,
                                has_image, picture_file, has_differs, differs_checks, refs, search_text, search_vec
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s::jsonb, %s,
                                to_tsvector('simple', coalesce(%s,'') || ' ' || coalesce(%s,'') || ' ' || coalesce(%s,'') || ' ' || %s)
                            )
                            ON CONFLICT (id) DO UPDATE SET
                                title=EXCLUDED.title, artist=EXCLUDED.artist,
                                record_ids=EXCLUDED.record_ids, source_kinds=EXCLUDED.source_kinds,
                                has_image=EXCLUDED.has_image, picture_file=EXCLUDED.picture_file,
                                refs=EXCLUDED.refs, search_text=EXCLUDED.search_text, search_vec=EXCLUDED.search_vec
                            """,
                            (
                                nw["id"], nw["is_work"], nw["title"], nw["artist"], nw["artist_note"],
                                nw["primary_kind"], nw["kind_label"], nw["record_ids"], nw["source_kinds"],
                                nw["place_ids"], nw["place_kinds"], nw["primary_place_id"], nw["primary_place_name"],
                                nw["held_now"], nw["held_id"], nw["held_name"], nw["min_year"], nw["max_year"],
                                nw["has_image"], nw["picture_file"], nw["has_differs"], nw["differs_checks"],
                                json.dumps(nw["refs"], ensure_ascii=False), stxt,
                                nw["title"], nw["artist"], stxt, nw["id"],
                            ),
                        )
                    else:
                        cur.execute(
                            """
                            INSERT INTO verso_serve.works (
                                id, is_work, title, artist, artist_note, primary_kind, kind_label,
                                record_ids, source_kinds, place_ids, place_kinds, primary_place_id,
                                primary_place_name, held_now, held_id, held_name, min_year, max_year,
                                has_image, picture_file, has_differs, differs_checks, refs, search_vec
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s::jsonb,
                                to_tsvector('simple', coalesce(%s,'') || ' ' || coalesce(%s,'') || ' ' || coalesce(%s,'') || ' ' || %s)
                            )
                            ON CONFLICT (id) DO UPDATE SET
                                title=EXCLUDED.title, artist=EXCLUDED.artist,
                                record_ids=EXCLUDED.record_ids, source_kinds=EXCLUDED.source_kinds,
                                has_image=EXCLUDED.has_image, picture_file=EXCLUDED.picture_file,
                                refs=EXCLUDED.refs, search_vec=EXCLUDED.search_vec
                            """,
                            (
                                nw["id"], nw["is_work"], nw["title"], nw["artist"], nw["artist_note"],
                                nw["primary_kind"], nw["kind_label"], nw["record_ids"], nw["source_kinds"],
                                nw["place_ids"], nw["place_kinds"], nw["primary_place_id"], nw["primary_place_name"],
                                nw["held_now"], nw["held_id"], nw["held_name"], nw["min_year"], nw["max_year"],
                                nw["has_image"], nw["picture_file"], nw["has_differs"], nw["differs_checks"],
                                json.dumps(nw["refs"], ensure_ascii=False),
                                nw["title"], nw["artist"], nw["held_name"], nw["id"],
                            ),
                        )
            pg.commit()

        summary["akmon_facts_applied"] = len(akmon_facts)
        summary["elapsed_s"] = round(time.monotonic() - t0, 2)
        print("[er-fix] APPLIED:", json.dumps(summary, indent=2), flush=True)
        return summary
    finally:
        store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Fix over-clustered ProvenanceWorks in Akmon + verso_serve.")
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--branch", default="default")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    run_entity_resolution_fix(args.dsn, branch=args.branch, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
