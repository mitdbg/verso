#!/usr/bin/env python3
"""Akmon Typed Human Trail, Transfer/Duress Separation, ERR Jeu de Paume & Q1-Q4 Extractor.

Reads canonical records from Akmon/Verso across high-value wartime sources
(``diplomatie_209sup``, ``err_card``, ``goering_record``, ``ruling``, ``knoedler``,
and VLM-OCR-enriched NARA ``card`` records) and emits source-attributed:
  - ``ProvenanceActor`` nodes
  - ``EventClaim`` nodes (separating transfer event kind from independent ``duress``)
  - ``claim_documented_in`` and ``actor_participates_in`` edges into Akmon
  - Synchronized serving rows in ``verso_serve.claim_evidence``, ``actors``,
    ``actor_kinds``, ``event_claims``, ``event_subjects``, and ``event_parties``.

Strictly enforces Verso Tier-0 epistemic invariants:
  - Never uses flat "perpetrator" or "victim" labels.
  - Anchors every claim to an explicit record_id, locator, and reading SHA-256.
  - Keeps transfer event kind (seizure, purchase, transfer, intake, restitution,
    decision, reported_loss) independent from ``duress`` (unstated, reported, qualified).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any, Mapping

_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20[0-2]\d)\b")
_DURESS_CUE = re.compile(
    r"\b(?:confiscat|seiz|beschlagnahm|spoliat|zwangsverkauf|forced\s+sale|"
    r"verfolgungsbedingt|arisiert|aryaniz|gestapo|vugesta|m-?aktion|m[öo]bel-?aktion|"
    r"err\b|einsatzstab|sicherstellung|vol[ée]?|pill[ée]?|saisi[e]?)\b",
    re.I,
)
_PURCHASE_CUE = re.compile(r"\b(?:kauf|ankauf|purchase|bought|sold|sale|auction|versteigerung|erwerb|achet[ée]?|vente)\b", re.I)
_RESTIT_YES = re.compile(r"\b(?:oui|restitu[ée]?|zur[üu]ckgestellt|ausgefolgt|empfiehlt\s+die\s+[üu]bereignung|übereignung\s+empfohlen|return(?:ed)?\s+to\s+heirs)\b", re.I)
_RESTIT_NO = re.compile(r"\b(?:keine\s+[üu]bereignung|nicht\s+ausgefolgt|keine\s+r[üu]ckstellung|not\s+recommended)\b", re.I)

_PLACEHOLDERS = frozenset({
    "", "-", "—", "?", "none", "unknown", "unbekannt", "inconnu", "inconnue",
    "n/a", "n.a.", "na", "[redacted]", "redacted", "anonymous", "anonyme",
})


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _slug(text: str, max_len: int = 68) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    if not s:
        s = _sha(text or "empty")[:12]
    if len(s) > max_len:
        s = f"{s[: max_len - 9]}-{_sha(text)[:8]}"
    return s


def _clean_label(raw: str) -> str:
    s = re.sub(r"\s+", " ", (raw or "")).strip(" ;,.-")
    if " — " in s:
        s = s.split(" — ", 1)[0].strip()
    if s.lower() in _PLACEHOLDERS or len(s) < 2:
        return ""
    return s[:160]


def _years(text: str) -> tuple[int | None, int | None]:
    ys = [int(y) for y in _YEAR_RE.findall(text or "")]
    return (min(ys), max(ys)) if ys else (None, None)


def _infer_actor_kind(label: str, default_kind: str = "") -> str:
    low = label.lower()
    if any(w in low for w in ("err", "einsatzstab", "gestapo", "vugesta", "sonderauftrag", "linz", "commission", "beirat", "ministry", "collecting point", "ccp")):
        return "agency"
    if any(w in low for w in ("dorotheum", "lange", "weinmüller", "weinmuller", "lempertz", "lepke", "graupe", "drouot", "charpentier", "christie", "sotheby")):
        return "auction_house"
    if any(w in low for w in ("galerie", "gallery", "kunsthandlung", "knoedler", "wildenstein", "haberstock", "böhler", "boehler", "rosenberg", "goudstikker", "seligmann", "duveen")):
        return "dealer"
    if any(w in low for w in ("museum", "musée", "pinakothek", "louvre", "belvedere", "albertina", "kunsthistorisches", "rijksmuseum")):
        return "museum"
    if any(w in low for w in ("collection", "sammlung", "succession", "nachlass", "estate", "fonds")):
        return "collection"
    return default_kind


def extract_human_trail_for_record(
    rid: str,
    kind: str,
    title: str,
    body: Mapping[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    """Deterministically extract source-attributed actors & typed events for one record."""
    fmap: dict[str, list[str]] = {}
    for f in (body.get("fields") or []):
        if isinstance(f, Mapping) and f.get("label") and f.get("value"):
            fmap.setdefault(str(f["label"]).strip().lower(), []).append(str(f["value"]).strip())

    def first(keys: tuple[str, ...]) -> str:
        for k in keys:
            vals = fmap.get(k)
            if vals:
                return vals[0]
        return ""

    src_name = str((body.get("source") or {}).get("name") or kind)
    evidence: list[dict[str, Any]] = []
    actors: dict[str, dict[str, Any]] = {}
    actor_kinds: dict[tuple[str, str, str], dict[str, Any]] = {}
    events: list[dict[str, Any]] = []
    subjects: list[dict[str, Any]] = []
    parties: list[dict[str, Any]] = []

    def add_ev(locator: str, reading: str) -> str:
        clean = reading[:1800]
        rsha = _sha(clean)
        eid = f"ev:{_sha(f'{rid}|ht2|{locator}|{rsha}')[:20]}"
        evidence.append({
            "id": eid, "record_id": rid, "source_family": kind, "source_revision": "ht2",
            "locator": locator, "reader": "verso-human-trail:v2", "reading": clean,
            "reading_sha256": rsha, "graph_public": True, "public_excerpt": clean[:300],
        })
        return eid

    def add_actor(ns: str, label: str, ev_id: str, *, entity_kind: str = "unknown", default_ak: str = "") -> str | None:
        lbl = _clean_label(label)
        if not lbl:
            return None
        aid = f"actor:{ns}:{_slug(lbl)}"
        if aid not in actors:
            actors[aid] = {"id": aid, "label": lbl, "entity_kind": entity_kind}
        ak = _infer_actor_kind(lbl, default_ak)
        if ak:
            actor_kinds[(aid, ak, ev_id)] = {"actor_id": aid, "kind": ak, "evidence_id": ev_id}
        return aid

    def add_event(
        ev_id: str,
        ev_kind: str,
        *,
        duress: str = "unstated",
        stance: str = "stated",
        date_words: str = "",
        y0: int | None = None,
        y1: int | None = None,
        order: int = 0,
        subj_desc: str = "",
        party_list: list[tuple[str | None, str, str]] = (),
    ) -> None:
        cl_id = f"cl:{_sha(f'{rid}|{ev_id}|{ev_kind}|{order}')[:20]}"
        events.append({
            "id": cl_id, "evidence_id": ev_id, "kind": ev_kind, "stance": stance,
            "duress": duress, "attributed_to": src_name[:200], "date_words": date_words[:120] or None,
            "y0": y0, "y1": y1, "source_order": order,
        })
        sdesc = (subj_desc or title or rid)[:240]
        skey = f"obj:{_slug(str(body.get('object_category') or title[:40]), 40)}"
        subjects.append({
            "event_id": cl_id, "subject_key": skey, "evidence_id": ev_id,
            "description": sdesc, "unit": "object", "quantity_min": None, "quantity_max": None,
        })
        for idx, (aid, role, written) in enumerate(party_list):
            if not aid:
                continue
            pid = f"pt:{_sha(f'{cl_id}|{aid}|{role}|{idx}')[:20]}"
            parties.append({
                "id": pid, "event_id": cl_id, "subject_key": skey, "actor_id": aid,
                "place_id": None, "role": role, "written": written[:200],
                "stance": stance, "evidence_id": ev_id,
            })

    # 1. French MAE 209SUP (Q3 M-Aktion / ERR / Q1 Vienna claims / restitution outcomes)
    if kind == "diplomatie_209sup":
        claimant = first(("claimant / owner",))
        circ = first(("circumstances of loss",))
        loss_dt = first(("loss date",))
        loss_loc = first(("loss locality",))
        depot = first(("discovery depot", "collecting point"))
        rest_flag = first(("restituted",))
        rest_to = first(("restituted to",))
        rest_dt = first(("restitution date",))
        obj_cat = first(("object category", "nature"))

        if claimant or circ or loss_loc:
            reading = f"209SUP loss/claim ({obj_cat}): claimant={claimant}; locality={loss_loc}; date={loss_dt}; circumstances={circ}"
            ev_id = add_ev("209sup:loss", reading)
            y0, y1 = _years(loss_dt)
            duress = "reported" if (_DURESS_CUE.search(circ) or (y0 and 1938 <= y0 <= 1945)) else "unstated"
            ek = "seizure" if _DURESS_CUE.search(circ) else "reported_loss"
            plist: list[tuple[str | None, str, str]] = []
            if claimant:
                plist.append((add_actor("owner", claimant, ev_id, entity_kind="person"), "claimant", claimant))
            if depot:
                plist.append((add_actor("site", depot, ev_id, entity_kind="organization", default_ak="agency"), "destination", depot))
            add_event(ev_id, ek, duress=duress, date_words=loss_dt, y0=y0, y1=y1, order=1, subj_desc=f"{obj_cat}: {title}", party_list=plist)

        if rest_flag.upper().startswith("OUI") or rest_to:
            reading = f"209SUP restitution: restituted={rest_flag}; date={rest_dt}; recipient={rest_to}"
            ev_id = add_ev("209sup:restitution", reading)
            y0, y1 = _years(rest_dt)
            plist = []
            if rest_to:
                plist.append((add_actor("owner", rest_to, ev_id, entity_kind="person"), "recipient", rest_to))
            elif claimant:
                plist.append((add_actor("owner", claimant, ev_id, entity_kind="person"), "recipient", claimant))
            add_event(ev_id, "restitution", duress="unstated", date_words=rest_dt, y0=y0, y1=y1, order=2, subj_desc=f"{obj_cat}: {title}", party_list=plist)

    # 2. ERR Jeu de Paume cards (Q4 network: collection/owner -> ERR Jeu de Paume -> depot/destination)
    elif kind == "err_card":
        owner = first(("owner", "collection", "previous owner", "pre-war owner", "collection name"))
        depot = first(("repository", "location", "destination", "transferred to", "depot", "post-war location", "notes"))
        inv = first(("inventory no.", "err number", "inventory number"))
        if owner or depot:
            reading = f"ERR Jeu de Paume card ({inv}): collection/owner={owner}; storage/destination={depot}"
            ev_id = add_ev("err:jeu_de_paume", reading)
            jdp_aid = add_actor("agency", "ERR Jeu de Paume (Paris)", ev_id, entity_kind="organization", default_ak="agency")
            plist = [(jdp_aid, "custodian", "ERR Jeu de Paume (Paris)")]
            if owner:
                plist.append((add_actor("collection", owner, ev_id, entity_kind="group", default_ak="collection"), "reported_owner", owner))
            if depot:
                # Extract canonical ERR transfer destinations (Neuschwanstein, Buxheim, Nikolsburg, Kogl, Altaussee, Göring, Linz)
                for dest_name in ("Neuschwanstein", "Buxheim", "Nikolsburg", "Kogl", "Altaussee", "Munich CCP", "Sonderauftrag Linz", "Hermann Göring Collection"):
                    if dest_name.lower().split()[0] in depot.lower():
                        plist.append((add_actor("depot", dest_name, ev_id, entity_kind="organization", default_ak="agency"), "destination", dest_name))
            add_event(ev_id, "seizure", duress="reported", date_words="1940-1944", y0=1940, y1=1944, order=1, subj_desc=title, party_list=plist)

    # 3. DHM Göring records (Q2 human trail: dealers, purchase vs seizure)
    elif kind == "goering_record":
        prov = first(("provenance", "provenienz", "vorbesitzer", "acquisition", "erwerb", "dealer", "händler"))
        if prov:
            reading = f"DHM Göring record: {prov}"
            ev_id = add_ev("goering:acquisition", reading)
            y0, y1 = _years(prov)
            is_seiz = bool(_DURESS_CUE.search(prov))
            is_buy = bool(_PURCHASE_CUE.search(prov))
            ek = "seizure" if (is_seiz and not is_buy) else "purchase" if is_buy else "transfer"
            duress = "reported" if is_seiz else "unstated"
            g_aid = add_actor("collection", "Hermann Göring Collection", ev_id, entity_kind="collection", default_ak="collection")
            plist = [(g_aid, "recipient", "Hermann Göring Collection")]
            # Link major wartime dealers named in Göring provenance
            for dname in ("Walter Andreas Hofer", "Bruno Lohse", "Karl Haberstock", "Alois Miedl", "Goudstikker", "Julius Böhler", "Gustav Rochlitz", "Maria Almas-Dietrich", "Hans W. Lange", "Adolf Weinmüller", "Galerie Fischer", "ERR Jeu de Paume"):
                key = dname.split()[-1].lower()
                if key in prov.lower():
                    plist.append((add_actor("dealer", dname, ev_id, entity_kind="person", default_ak="dealer"), "intermediary", dname))
            add_event(ev_id, ek, duress=duress, y0=y0, y1=y1, order=1, subj_desc=title, party_list=plist)

    # 4. VLM-OCR-enriched NARA Property Cards (Q2 human trail from newly transcribed fields!)
    elif kind == "card":
        ocr_owner = first(("presumed owner", "presumed owner (ocr)"))
        ocr_hist = first(("history / ownership", "history / ownership (ocr)"))
        if ocr_owner or ocr_hist:
            reading = f"NARA card OCR: presumed_owner={ocr_owner}; history={ocr_hist}"
            ev_id = add_ev("card:vlm_ocr", reading)
            y0, y1 = _years(ocr_hist)
            is_seiz = bool(_DURESS_CUE.search(ocr_hist))
            is_buy = bool(_PURCHASE_CUE.search(ocr_hist))
            ek = "seizure" if (is_seiz and not is_buy) else "purchase" if is_buy else "transfer"
            duress = "reported" if is_seiz else "unstated"
            plist = []
            if ocr_owner:
                plist.append((add_actor("owner", ocr_owner, ev_id, entity_kind="person"), "presumed_owner", ocr_owner))
            for dname in ("Karl Haberstock", "Maria Almas-Dietrich", "Julius Böhler", "Hans Posse", "Hermann Voss", "Adolf Weinmüller", "Hans W. Lange", "Dorotheum", "Bruno Lohse", "Walter Andreas Hofer", "Sonderauftrag Linz"):
                key = dname.split()[-1].lower()
                if key in ocr_hist.lower():
                    plist.append((add_actor("dealer", dname, ev_id, entity_kind="person", default_ak="dealer"), "intermediary", dname))
            if plist:
                add_event(ev_id, ek, duress=duress, y0=y0, y1=y1, order=1, subj_desc=title, party_list=plist)

    # 5. Austrian & UK Restitution Commission Rulings (Q1 Vienna 1938 Anschluss outcomes!)
    elif kind == "ruling":
        full_txt = " ".join(v for vals in fmap.values() for v in vals[:2])
        if full_txt:
            reading = f"Commission ruling ({title}): {full_txt[:600]}"
            ev_id = add_ev("ruling:decision", reading)
            y0, y1 = _years(full_txt)
            is_austrian = "austrian" in src_name.lower() or "beirat" in full_txt.lower() or "wien" in full_txt.lower()
            body_lbl = "Austrian Art Restitution Advisory Board" if is_austrian else src_name
            b_aid = add_actor("agency", body_lbl, ev_id, entity_kind="organization", default_ak="agency")
            duress = "reported" if (_DURESS_CUE.search(full_txt) or "1938" in full_txt or "anschluss" in full_txt.lower()) else "unstated"
            ek = "restitution" if (_RESTIT_YES.search(full_txt) and not _RESTIT_NO.search(full_txt)) else "decision"
            add_event(ev_id, ek, duress=duress, y0=y0, y1=y1, order=1, subj_desc=title, party_list=[(b_aid, "issuing_body", body_lbl)])

    return {
        "evidence": evidence,
        "actors": list(actors.values()),
        "actor_kinds": list(actor_kinds.values()),
        "events": events,
        "subjects": subjects,
        "parties": parties,
    }


def run_human_trail_extraction(
    dsn: str,
    *,
    branch: str = "default",
    batch_size: int = 20_000,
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

    all_ev: dict[str, dict[str, Any]] = {}
    all_actors: dict[str, dict[str, Any]] = {}
    all_ak: dict[tuple[str, str, str], dict[str, Any]] = {}
    all_events: dict[str, dict[str, Any]] = {}
    all_subjects: dict[tuple[str, str], dict[str, Any]] = {}
    all_parties: dict[str, dict[str, Any]] = {}
    by_kind_counts: dict[str, int] = {}

    try:
        with psycopg.connect(dsn) as conn:
            with conn.cursor(name="ht_records_cur") as cur:
                cur.itersize = 10_000
                cur.execute(
                    """
                    SELECT id, kind, title, body
                    FROM verso_serve.records
                    WHERE kind IN ('diplomatie_209sup', 'err_card', 'goering_record', 'ruling')
                       OR (kind = 'card' AND body::text LIKE '%Presumed owner%')
                    """
                )
                for rid, kind, title, body in cur:
                    if not isinstance(body, dict):
                        continue
                    ext = extract_human_trail_for_record(str(rid), str(kind), str(title or rid), body)
                    if not ext["events"]:
                        continue
                    by_kind_counts[str(kind)] = by_kind_counts.get(str(kind), 0) + len(ext["events"])
                    for x in ext["evidence"]:
                        all_ev[x["id"]] = x
                    for x in ext["actors"]:
                        all_actors.setdefault(x["id"], x)
                    for x in ext["actor_kinds"]:
                        all_ak[(x["actor_id"], x["kind"], x["evidence_id"])] = x
                    for x in ext["events"]:
                        all_events[x["id"]] = x
                    for x in ext["subjects"]:
                        all_subjects[(x["event_id"], x["subject_key"])] = x
                    for x in ext["parties"]:
                        all_parties[x["id"]] = x

        print(
            f"[human-trail] Extracted {len(all_events):,} typed EventClaims, "
            f"{len(all_actors):,} actors, {len(all_parties):,} party links ({by_kind_counts})",
            flush=True,
        )

        # 1. Write canonical ProvenanceActor + EventClaim + Edges into Akmon Chronos graph
        akmon_facts: list[NodeFact | EdgeFact] = []
        ak_by_actor: dict[str, set[str]] = {}
        for aid, ak, _ in all_ak:
            ak_by_actor.setdefault(aid, set()).add(ak)
        for a in all_actors.values():
            akmon_facts.append(
                NodeFact(
                    node_id=f"provactor:{a['id']}",
                    subtype="provenance_actor",
                    attrs={
                        "actor_id": a["id"],
                        "label": a["label"],
                        "entity_kind": a["entity_kind"],
                        "kinds_json": json.dumps(sorted(ak_by_actor.get(a["id"], set())), ensure_ascii=False),
                    },
                    source_record_id={"actor_id": a["id"]},
                    source_revision={"v": "ht2"},
                )
            )

        subj_by_ev = {ev_id: s for (ev_id, _), s in all_subjects.items()}
        for cl in all_events.values():
            ev = all_ev[cl["evidence_id"]]
            s = subj_by_ev.get(cl["id"], {})
            cnid = f"eventclaim:{cl['id']}"
            akmon_facts.append(
                NodeFact(
                    node_id=cnid,
                    subtype="event_claim",
                    attrs={
                        "event_id": cl["id"],
                        "evidence_id": cl["evidence_id"],
                        "record_id": ev["record_id"],
                        "source_family": ev["source_family"],
                        "locator": ev["locator"],
                        "reading": ev["reading"],
                        "reading_sha256": ev["reading_sha256"],
                        "public_excerpt": ev["public_excerpt"] or "",
                        "graph_public": "true",
                        "event_kind": cl["kind"],
                        "stance": cl["stance"],
                        "duress": cl["duress"],
                        "attributed_to": cl["attributed_to"],
                        "date_words": cl["date_words"] or "",
                        "y0": str(cl["y0"]) if cl["y0"] is not None else "",
                        "y1": str(cl["y1"]) if cl["y1"] is not None else "",
                        "source_order": str(cl["source_order"]),
                        "subject_key": str(s.get("subject_key") or ""),
                        "subject_description": str(s.get("description") or ""),
                        "unit": str(s.get("unit") or "object"),
                    },
                    source_record_id={"event_id": cl["id"]},
                    source_revision={"v": "ht2"},
                )
            )
            akmon_facts.append(
                EdgeFact(
                    src=cnid,
                    dst=f"provrec:{ev['record_id']}",
                    edge_type="claim_documented_in",
                    attrs={"locator": ev["locator"]},
                    source_record_id={"claim_doc": f"{cl['id']}|{ev['record_id']}"},
                    source_revision={"v": "ht2"},
                )
            )

        for pt in all_parties.values():
            akmon_facts.append(
                EdgeFact(
                    src=f"provactor:{pt['actor_id']}",
                    dst=f"eventclaim:{pt['event_id']}",
                    edge_type="actor_participates_in",
                    attrs={"role": pt["role"], "written": pt["written"], "stance": pt["stance"]},
                    source_record_id={"party_id": pt["id"]},
                    source_revision={"v": "ht2"},
                )
            )

        obs = datetime.now(timezone.utc)
        run_id = f"run:human_trail:{int(time.time())}"
        for start in range(0, len(akmon_facts), batch_size):
            store.apply_facts(
                akmon_facts[start : start + batch_size],
                branch=branch,
                source="system:verso_human_trail_v2",
                run_id=run_id,
                observed_at=obs,
                strict_endpoints=False,
            )

        # 2. Upsert into verso_serve actor/event tables cleanly (idempotent ON CONFLICT DO NOTHING)
        with psycopg.connect(dsn, autocommit=False) as pg:
            with pg.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO verso_serve.claim_evidence (
                        id, record_id, source_family, source_revision, locator, reader,
                        reading, reading_sha256, graph_public, public_excerpt
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT DO NOTHING
                    """,
                    [
                        (
                            e["id"], e["record_id"], e["source_family"], e["source_revision"],
                            e["locator"], e["reader"], e["reading"], e["reading_sha256"],
                            e["graph_public"], e["public_excerpt"],
                        )
                        for e in all_ev.values()
                    ],
                )
                cur.executemany(
                    "INSERT INTO verso_serve.actors (id, label, entity_kind) VALUES (%s,%s,%s) ON CONFLICT (id) DO NOTHING",
                    [(a["id"], a["label"], a["entity_kind"]) for a in all_actors.values()],
                )
                cur.executemany(
                    "INSERT INTO verso_serve.actor_kinds (actor_id, kind, evidence_id) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                    [(ak["actor_id"], ak["kind"], ak["evidence_id"]) for ak in all_ak.values()],
                )
                cur.executemany(
                    """
                    INSERT INTO verso_serve.event_claims (
                        id, evidence_id, kind, stance, duress, attributed_to, date_words, y0, y1, source_order
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    [
                        (
                            c["id"], c["evidence_id"], c["kind"], c["stance"], c["duress"],
                            c["attributed_to"], c["date_words"], c["y0"], c["y1"], c["source_order"],
                        )
                        for c in all_events.values()
                    ],
                )
                cur.executemany(
                    """
                    INSERT INTO verso_serve.event_subjects (
                        event_id, subject_key, evidence_id, description, unit, quantity_min, quantity_max
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT DO NOTHING
                    """,
                    [
                        (
                            s["event_id"], s["subject_key"], s["evidence_id"],
                            s["description"], s["unit"], s["quantity_min"], s["quantity_max"],
                        )
                        for s in all_subjects.values()
                    ],
                )
                cur.executemany(
                    """
                    INSERT INTO verso_serve.event_parties (
                        id, event_id, subject_key, actor_id, place_id, role, written, stance, evidence_id
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    [
                        (
                            p["id"], p["event_id"], p["subject_key"], p["actor_id"],
                            p["place_id"], p["role"], p["written"], p["stance"], p["evidence_id"],
                        )
                        for p in all_parties.values()
                    ],
                )
            pg.commit()

        summary = {
            "events_extracted": len(all_events),
            "actors_extracted": len(all_actors),
            "parties_extracted": len(all_parties),
            "by_kind": by_kind_counts,
            "akmon_facts_applied": len(akmon_facts),
            "elapsed_s": round(time.monotonic() - t0, 1),
        }
        print("[human-trail] DONE:", json.dumps(summary, indent=2), flush=True)
        return summary
    finally:
        store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract typed Human Trail & ERR/Q1-Q4 claims into Akmon + verso_serve.")
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--branch", default="default")
    args = parser.parse_args()
    run_human_trail_extraction(args.dsn, branch=args.branch)


if __name__ == "__main__":
    main()
