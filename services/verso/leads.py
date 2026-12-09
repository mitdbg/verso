"""Cross-source candidate work linker (researcher leads).

Finds unjoined candidate records across distinct source families (e.g., museum
painting <-> Munich CCP card <-> ERR card <-> commission ruling <-> LostArt.de
<-> Heidelberg sale lot) based on:
  1. Shared normalized wartime/archive identifiers (Munich, Linz, MNR, JdP, ERR).
  2. Artist surname + meaningful title token overlap across distinct sources,
     optionally corroborated by dimension proximity (within ±3 cm).

Every result is explicitly marked as a ``researcher_lead`` for human
verification and never asserts identity or looting.
"""
from __future__ import annotations

import re
from typing import Any

from . import workbench as W

LEAD_DISCLAIMER = (
    "Candidate cross-source researcher lead based on shared identifiers or metadata overlap. "
    "Verify against primary archival records and visual evidence before asserting identity."
)

STOPWORDS = frozenset({
    "the", "and", "with", "from", "for", "of", "in", "on", "at", "to", "a", "an", "by", "or",
    "der", "die", "das", "und", "mit", "von", "zu", "im", "am", "ein", "eine", "einer", "des", "dem", "den",
    "le", "la", "les", "du", "de", "des", "et", "un", "une", "au", "aux", "dans", "sur", "par", "avec",
    "portrait", "study", "sketch", "painting", "untitled", "unknown", "anonymous", "school", "manner",
    "circle", "follower", "after", "style", "workshop", "bildnis", "landschaft", "stilleben", "landscape",
})

SIZE_TOLERANCE_CM = 3.0


def _tokens(text: str) -> set[str]:
    folded = W.fold(text)
    return {t for t in folded.split() if len(t) >= 3 and t not in STOPWORDS and not t.isdigit()}


def _surname(artist: str) -> str:
    if not artist:
        return ""
    cleaned = re.sub(r"\([^)]*\)", " ", artist)
    if "," in cleaned:
        cand = W.fold(cleaned.split(",")[0])
        parts = cand.split()
        return parts[-1] if parts else ""
    parts = [p for p in W.fold(cleaned).split() if len(p) >= 3 and p not in STOPWORDS]
    return parts[-1] if parts else ""


def _sizes_close(sizes_a: list[list[float]], sizes_b: list[list[float]]) -> bool:
    for a in sizes_a:
        if len(a) < 2:
            continue
        for b in sizes_b:
            if len(b) < 2:
                continue
            if (abs(a[0] - b[0]) <= SIZE_TOLERANCE_CM and abs(a[1] - b[1]) <= SIZE_TOLERANCE_CM) or (
                abs(a[0] - b[1]) <= SIZE_TOLERANCE_CM and abs(a[1] - b[0]) <= SIZE_TOLERANCE_CM
            ):
                return True
    return False


def find_candidate_leads(
    work: dict[str, Any],
    records: W.RecordStore,
    *,
    limit: int = 15,
) -> dict[str, Any]:
    """Return ranked cross-source researcher leads for a Verso work."""
    file_data = work.get("file") or {}
    own_records: list[dict[str, Any]] = file_data.get("records") or []
    own_ids = {str(r["id"]) for r in own_records if r.get("id")}
    own_kinds = {str(r.get("kind") or "") for r in own_records}
    if work.get("id"):
        own_ids.add(str(work["id"]))

    candidates: dict[str, dict[str, Any]] = {}

    def register(
        row: dict[str, Any],
        *,
        tier: str,
        score: float,
        reason: str,
    ) -> None:
        rid = str(row["id"])
        if rid in own_ids:
            return
        cross_source = row.get("kind") not in own_kinds
        bonus = 10.0 if cross_source else 0.0
        total_score = score + bonus
        existing = candidates.get(rid)
        if existing is None:
            candidates[rid] = {
                "id": rid,
                "title": row.get("title") or rid,
                "artist": row.get("artist") or "",
                "kind": row.get("kind") or "",
                "kind_label": row.get("kind_label") or row.get("kind") or "",
                "source_name": (row.get("source") or {}).get("name") or "",
                "ref": (row.get("source") or {}).get("ref") or "",
                "cross_source": cross_source,
                "tier": tier,
                "score": total_score,
                "reasons": [reason],
                "status": "researcher_lead",
            }
        else:
            if reason not in existing["reasons"]:
                existing["reasons"].append(reason)
            if total_score > existing["score"]:
                existing["score"] = total_score
                existing["tier"] = tier

    # Tier 1: Shared normalized wartime / archive identifiers
    use_pg_num = hasattr(records, "records_by_number")
    db = None if use_pg_num else records.db()
    stated_numbers = (file_data.get("numbers") or {}).get("stated") or []
    seen_num_queries: set[tuple[str, str]] = set()
    for num in stated_numbers:
        kind = str(num.get("kind") or "")
        norm = str(num.get("norm") or "")
        val = str(num.get("value") or norm)
        if not kind or not norm or kind not in ("munich", "linz", "mnr", "jdp", "depot", "inventory", "card"):
            continue
        if (kind, norm) in seen_num_queries:
            continue
        seen_num_queries.add((kind, norm))
        if use_pg_num:
            matched_rows = records.records_by_number(kind, norm, limit=25)  # type: ignore[attr-defined]
        else:
            raw_rows = db.execute(  # type: ignore[union-attr]
                "select r.* from numbers n join records r on r.id = n.record_id where n.kind = ? and n.norm = ? limit 25",
                (kind, norm),
            ).fetchall()
            matched_rows = [records.row(r) for r in raw_rows]
        for row_dict in matched_rows:
            register(
                row_dict,
                tier="shared_identifier",
                score=85.0,
                reason=f"Shared {W.number_name(kind)}: {val}",
            )

    # Tier 2: Artist surname + meaningful title token overlap (+ optional size check)
    summary = work.get("summary") or {}
    title = str(summary.get("title") or (own_records[0].get("title") if own_records else "") or "")
    artist = str(summary.get("artist") or (own_records[0].get("artist") if own_records else "") or "")
    surname = _surname(artist)
    title_toks = _tokens(title)

    own_sizes: list[list[float]] = []
    for rid in list(own_ids)[:4]:
        body = records.body(rid)
        if body and isinstance(body.get("size"), list):
            own_sizes.extend(s for s in body["size"] if isinstance(s, list) and len(s) >= 2)

    if surname and title_toks:
        # Query top distinctive title tokens with artist surname via RecordStore.search
        top_title = sorted(title_toks, key=len, reverse=True)[:2]
        query = f"{surname} {' '.join(top_title)}"
        try:
            search_res = records.search(query, kind="", offset=0, limit=30)
            hits = search_res.get("text") or []
        except Exception:
            hits = []

        for hit in hits:
            hid = str(hit.get("id") or "")
            if not hid or hid in own_ids:
                continue
            hit_artist = str(hit.get("artist") or "")
            hit_title = str(hit.get("title") or "")
            hit_surname = _surname(hit_artist)
            # Require artist surname match in artist field or full text
            if surname != hit_surname and surname not in W.fold(hit_artist):
                continue
            overlap = title_toks & _tokens(hit_title)
            if not overlap:
                continue

            score = 40.0 + min(25.0, len(overlap) * 10.0)
            tier = "artist_title"
            reason = f"Matching artist ({surname.title()}) and title terms ({', '.join(sorted(overlap)[:4])})"

            if own_sizes:
                body = records.body(hid)
                if body and isinstance(body.get("size"), list) and _sizes_close(own_sizes, body["size"]):
                    score += 20.0
                    tier = "artist_title_size"
                    reason += f"; dimensions within ±{SIZE_TOLERANCE_CM:g} cm"

            register(hit, tier=tier, score=score, reason=reason)

    ranked = sorted(
        candidates.values(),
        key=lambda c: (-float(c["score"]), 0 if c["cross_source"] else 1, c["title"]),
    )[: max(1, min(limit, 50))]

    # Strip internal raw float score before returning (never show opaque confidence scores!)
    cleaned = [{k: v for k, v in c.items() if k != "score"} for c in ranked]
    return {
        "work_id": str(work.get("id") or ""),
        "disclaimer": LEAD_DISCLAIMER,
        "total": len(cleaned),
        "leads": cleaned,
    }
