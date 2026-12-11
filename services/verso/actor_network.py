"""Source-attributed Actor / Human Trail & ERR Jeu de Paume network extractor and query engine.

Every node and edge is anchored to an explicit ``claim_evidence`` row pointing back to a
specific record, locator, and verbatim reading. This module enforces Verso's epistemic rules:
- Never assigns flat "perpetrator" or "victim" labels.
- Never crosses multiple owners x multiple collections into fabricated pairwise edges.
- Separates transfer event kind (purchase, seizure, intake, transfer, repatriation, decision)
  from the independent ``duress`` qualifier (unstated, reported, qualified, denied, disputed).
- Labels ALIU index matches strictly as ``aliu_listed`` ("named in ALIU 1945–46 index").
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import threading
import time
import unicodedata
from typing import Any, Iterable, Mapping, Optional

_ACTOR_NET_LOCK = threading.Lock()
_ACTOR_NET_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_ACTOR_NET_TTL = 600.0
_ACTOR_NET_INFLIGHT: dict[tuple[Any, ...], threading.Lock] = {}
_ACTOR_DOSSIER_LOCK = threading.Lock()
_ACTOR_DOSSIER_CACHE: collections.OrderedDict[tuple[str, int], tuple[float, dict[str, Any] | None]] = collections.OrderedDict()
_ACTOR_DOSSIER_TTL = 600.0
_ACTOR_DOSSIER_INFLIGHT: dict[tuple[str, int], threading.Lock] = {}

ACTOR_NETWORK_DISCLAIMER = (
    "Source-attributed archival claims only. Actor roles reflect original source wording "
    "and never constitute a legal determination of ownership, duress, or wrongdoing."
)

_YEAR_RE = re.compile(r"\b(1[7-9]\d{2}|20[0-2]\d)\b")
_DURESS_RE = re.compile(
    r"\b(?:duress|forced\s+sale|zwangsverkauf|verfolgungsbedingt|confiscat\w*|seiz\w*|"
    r"beschlagnahm\w*|spoliat\w*|enteign\w*|arisiert\w*|aryaniz\w*)\b",
    re.I,
)
_LOT_CUES = re.compile(r"\b(?:kiste|crate|konvolut|lots?\b|collection\s+of|several|group\s+of|pieces|items)\b", re.I)
_PURCHASE_RE = re.compile(r"\b(?:kauf|ankauf|purchase\w*|bought|sold|sale|auction|versteigerung|erwerb)\b", re.I)
_SEIZURE_RE = re.compile(r"\b(?:beschlagnahm\w*|seiz\w*|confiscat\w*|sicherstellung|gestapo|vugesta|err\b|möbel-?aktion)\b", re.I)
_CONSIGN_RE = re.compile(r"\b(?:kommission|consign\w*|einlieferung)\b", re.I)


def _slug(text: str, *, max_len: int = 72) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    norm = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
    if not norm:
        norm = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    if len(norm) > max_len:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
        norm = f"{norm[: max_len - 9]}-{digest}"
    return norm


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _years_of(text: str | None) -> tuple[int | None, int | None]:
    if not text:
        return None, None
    ys = [int(y) for y in _YEAR_RE.findall(text)]
    return (min(ys), max(ys)) if ys else (None, None)


_PLACEHOLDER_LABELS = frozenset({
    "[redacted]", "redacted", "n.a", "n.a.", "n/a", "na", "none", "unknown",
    "unbekannt", "inconnu", "inconnue", "anonymous", "anonyme", "anon", "-", "—", "?",
})


def _clean_party_label(raw: str) -> str:
    text = re.sub(r"\s+", " ", raw).strip(" ;,.-")
    low = text.lower()
    if "street address withheld" in low or low in _PLACEHOLDER_LABELS:
        return ""
    # Strip trailing location after em-dash on ERR owner strings ("Alphonse Kann — St-Germain-en-Laye, France")
    if " — " in text:
        text = text.split(" — ", 1)[0].strip()
    elif " -- " in text:
        text = text.split(" -- ", 1)[0].strip()
    if text.lower() in _PLACEHOLDER_LABELS:
        return ""
    return text[:180]


def _classify_unit(title: str, fields_map: Mapping[str, list[str]]) -> str:
    joined = " ".join([title] + [v for vals in fields_map.values() for v in vals[:2]])
    if _LOT_CUES.search(joined):
        return "lot"
    return "object"


def extract_record_claims(record: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Extract normalized, source-attributed claim rows from a single Verso record dict."""
    rid = str(record.get("id") or "").strip()
    kind = str(record.get("kind") or "").strip()
    title = str(record.get("title") or rid).strip()
    source = record.get("source") if isinstance(record.get("source"), Mapping) else {}
    src_name = str(source.get("name") or kind).strip()
    fields_raw = record.get("fields") if isinstance(record.get("fields"), list) else []
    checks_raw = record.get("checks") if isinstance(record.get("checks"), list) else []

    fields_by_label: dict[str, list[str]] = collections.defaultdict(list)
    for f in fields_raw:
        if isinstance(f, Mapping) and f.get("label") and f.get("value"):
            lbl = str(f["label"]).strip().lower()
            val = str(f["value"]).strip()
            if val:
                fields_by_label[lbl].append(val)

    evidence: list[dict[str, Any]] = []
    actors: dict[str, dict[str, Any]] = {}
    actor_kinds: dict[tuple[str, str, str], dict[str, Any]] = {}
    events: list[dict[str, Any]] = []
    subjects: list[dict[str, Any]] = []
    parties: list[dict[str, Any]] = []

    unit = _classify_unit(title, fields_by_label)
    reader = "verso-extractor:v1"

    def add_evidence(locator: str, reading: str, *, graph_public: bool = True) -> str:
        clean_reading = reading[:2000]
        rsha = _sha(clean_reading)
        eid = f"ev:{_sha(f'{rid}|v1|{locator}|{reader}|{rsha}')[:20]}"
        evidence.append({
            "id": eid,
            "record_id": rid,
            "source_family": kind,
            "source_revision": "v1",
            "locator": locator,
            "reader": reader,
            "reading": clean_reading,
            "reading_sha256": rsha,
            "graph_public": graph_public,
            "public_excerpt": clean_reading[:320] if graph_public else None,
        })
        return eid

    def ensure_actor(namespace: str, label: str, *, entity_kind: str = "unknown") -> str:
        aid = f"actor:{namespace}:{_slug(label)}"
        if aid not in actors:
            actors[aid] = {"id": aid, "label": label, "entity_kind": entity_kind}
        return aid

    def tag_actor_kind(actor_id: str, akind: str, ev_id: str) -> None:
        key = (actor_id, akind, ev_id)
        if key not in actor_kinds:
            actor_kinds[key] = {"actor_id": actor_id, "kind": akind, "evidence_id": ev_id}

    def add_event(
        *,
        ev_id: str,
        suffix: str,
        event_kind: str,
        date_words: str | None = None,
        duress: str = "unstated",
        attributed_to: str = "",
        source_order: int = 0,
    ) -> str:
        cid = f"clm:{_sha(f'{rid}|{suffix}|{event_kind}|{source_order}')[:20]}"
        y0, y1 = _years_of(date_words)
        events.append({
            "id": cid,
            "evidence_id": ev_id,
            "kind": event_kind,
            "stance": "stated",
            "duress": duress,
            "attributed_to": attributed_to or src_name,
            "date_words": date_words,
            "y0": y0,
            "y1": y1,
            "source_order": source_order,
        })
        subjects.append({
            "event_id": cid,
            "subject_key": "primary",
            "evidence_id": ev_id,
            "description": title[:300],
            "unit": unit,
            "quantity_min": 1 if unit == "object" else None,
            "quantity_max": 1 if unit == "object" else None,
        })
        return cid

    def add_party(
        *,
        event_id: str,
        ev_id: str,
        role: str,
        written: str,
        actor_id: str | None = None,
        place_id: str | None = None,
        idx: int = 0,
    ) -> None:
        pid = f"pty:{_sha(f'{event_id}|{role}|{actor_id or place_id or written}|{idx}')[:20]}"
        parties.append({
            "id": pid,
            "event_id": event_id,
            "subject_key": "primary",
            "actor_id": actor_id,
            "place_id": place_id,
            "role": role,
            "written": written[:300],
            "stance": "stated",
            "evidence_id": ev_id,
        })

    # ---- 1. ERR Jeu de Paume cards ----
    if kind == "err_card":
        # Collection mention (kept separate from Owner — never Cartesian-crossed)
        for i, raw_coll in enumerate(fields_by_label.get("collection", [])):
            clean_c = _clean_party_label(raw_coll)
            if not clean_c:
                continue
            ev_id = add_evidence(f"field:Collection[{i}]", raw_coll)
            aid = ensure_actor("collection", clean_c, entity_kind="group")
            tag_actor_kind(aid, "collection", ev_id)
            cid = add_event(ev_id=ev_id, suffix=f"coll:{i}", event_kind="archival_mention", source_order=0)
            add_party(event_id=cid, ev_id=ev_id, role="collection", written=raw_coll, actor_id=aid, idx=i)

        # Reported owners (each occurrence gets its own event claim)
        for i, raw_own in enumerate(fields_by_label.get("owner", [])):
            clean_o = _clean_party_label(raw_own)
            if not clean_o or clean_o.lower() in ("unknown", "unbekannt", "n/a"):
                continue
            ev_id = add_evidence(f"field:Owner[{i}]", raw_own)
            aid = ensure_actor("owner", clean_o, entity_kind="person")
            cid = add_event(ev_id=ev_id, suffix=f"owner:{i}", event_kind="archival_mention", source_order=1)
            add_party(event_id=cid, ev_id=ev_id, role="reported_owner", written=raw_own, actor_id=aid, idx=i)

        # Intake (e.g., Jeu de Paume, Louvre)
        intake_date = (fields_by_label.get("intake date") or [None])[0]
        for i, raw_intake in enumerate(fields_by_label.get("intake place", [])):
            clean_in = _clean_party_label(raw_intake)
            if not clean_in:
                continue
            ev_id = add_evidence(f"field:Intake place[{i}]", f"{raw_intake} ({intake_date})" if intake_date else raw_intake)
            aid = ensure_actor("agency", clean_in, entity_kind="organization")
            tag_actor_kind(aid, "agency", ev_id)
            cid = add_event(ev_id=ev_id, suffix=f"intake:{i}", event_kind="intake", date_words=intake_date, source_order=2)
            add_party(event_id=cid, ev_id=ev_id, role="site", written=raw_intake, actor_id=aid, idx=i)

        # Ordered transfer steps
        for i, raw_tr in enumerate(fields_by_label.get("transfer places and dates, in the card's order", [])):
            steps = [s.strip() for s in re.split(r"\n|;", raw_tr) if s.strip()]
            for step_idx, step_txt in enumerate(steps[:8]):
                place_part = re.split(r"\s*[\(\[]|\s*,\s*\d{2,4}", step_txt, maxsplit=1)[0].strip(" :-,;")
                if not place_part or len(place_part) < 2:
                    continue
                ev_id = add_evidence(f"field:Transfer[{i}.{step_idx}]", step_txt)
                aid = ensure_actor("custodian", place_part, entity_kind="organization")
                tag_actor_kind(aid, "agency", ev_id)
                cid = add_event(
                    ev_id=ev_id,
                    suffix=f"transfer:{i}:{step_idx}",
                    event_kind="transfer",
                    date_words=step_txt,
                    source_order=10 + step_idx,
                )
                add_party(event_id=cid, ev_id=ev_id, role="destination", written=step_txt, actor_id=aid, idx=step_idx)

        # Repatriation / restitution
        rest_date = (fields_by_label.get("restitution date") or [None])[0]
        for i, raw_rep in enumerate(fields_by_label.get("repatriation, as the card lists it", [])):
            clean_r = _clean_party_label(raw_rep)
            if not clean_r:
                continue
            ev_id = add_evidence(f"field:Repatriation[{i}]", raw_rep)
            aid = ensure_actor("recipient", clean_r, entity_kind="organization")
            tag_actor_kind(aid, "institution", ev_id)
            cid = add_event(
                ev_id=ev_id,
                suffix=f"repat:{i}",
                event_kind="repatriation",
                date_words=rest_date or raw_rep,
                source_order=30 + i,
            )
            add_party(event_id=cid, ev_id=ev_id, role="recipient", written=raw_rep, actor_id=aid, idx=i)

    # ---- 2. Munich CCP / Wiesbaden / Marburg property cards ----
    elif kind == "card":
        for lbl in ("presumed owner", "presumed owner (ocr)", "ocr presumed owner"):
            for i, raw_po in enumerate(fields_by_label.get(lbl, [])):
                clean_po = _clean_party_label(raw_po)
                if not clean_po or clean_po.lower() in ("unknown", "unbekannt", "none", "?", "-"):
                    continue
                ev_id = add_evidence(f"field:{lbl}[{i}]", raw_po)
                aid = ensure_actor("owner", clean_po, entity_kind="unknown")
                duress = "reported" if _DURESS_RE.search(raw_po) else "unstated"
                cid = add_event(ev_id=ev_id, suffix=f"po:{lbl}:{i}", event_kind="archival_mention", duress=duress, source_order=1)
                add_party(event_id=cid, ev_id=ev_id, role="presumed_owner", written=raw_po, actor_id=aid, idx=i)

        arr_date = (fields_by_label.get("arrival") or fields_by_label.get("ocr arrival date") or [None])[0]
        for lbl in ("depot", "ocr depot"):
            for i, raw_dep in enumerate(fields_by_label.get(lbl, [])):
                clean_d = _clean_party_label(raw_dep)
                if not clean_d or len(clean_d) < 2:
                    continue
                ev_id = add_evidence(f"field:{lbl}[{i}]", raw_dep)
                aid = ensure_actor("custodian", clean_d, entity_kind="organization")
                tag_actor_kind(aid, "agency", ev_id)
                cid = add_event(ev_id=ev_id, suffix=f"depot:{lbl}:{i}", event_kind="transfer", date_words=arr_date, source_order=5)
                add_party(event_id=cid, ev_id=ev_id, role="custodian", written=raw_dep, actor_id=aid, idx=i)

    # ---- 3. DHM Sonderauftrag Linz & DHM Göring ----
    elif kind in ("dhm_linz", "goering_record"):
        acq_mode = " ".join(fields_by_label.get("acquisition mode", []) + fields_by_label.get("erwerbungsart", []))
        acq_date = (fields_by_label.get("acquisition date") or fields_by_label.get("erwerbungsdatum") or [None])[0]
        prov_txt = " ".join(fields_by_label.get("provenance", []) + fields_by_label.get("provenienz", []) + [acq_mode])
        event_kind = "unknown"
        if _SEIZURE_RE.search(acq_mode):
            event_kind = "seizure"
        elif _PURCHASE_RE.search(acq_mode):
            event_kind = "purchase"
        elif _CONSIGN_RE.search(acq_mode):
            event_kind = "consignment"
        duress = "reported" if _DURESS_RE.search(prov_txt) else "unstated"

        role_fields = (
            ("seller", "seller", "person"),
            ("verkäufer", "seller", "person"),
            ("consignor", "consignor", "unknown"),
            ("einlieferer", "consignor", "unknown"),
            ("intermediary", "intermediary", "unknown"),
            ("vermittler", "intermediary", "unknown"),
            ("former owner", "reported_owner", "person"),
            ("vorbesitzer", "reported_owner", "person"),
        )
        for lbl, role, ekind in role_fields:
            for i, raw_val in enumerate(fields_by_label.get(lbl, [])):
                clean_v = _clean_party_label(raw_val)
                if not clean_v or clean_v.lower() in ("unknown", "unbekannt"):
                    continue
                ev_id = add_evidence(f"field:{lbl}[{i}]", raw_val)
                aid = ensure_actor("party", clean_v, entity_kind=ekind)
                if role in ("seller", "intermediary") and re.search(r"\b(?:galerie|gallery|kunsthandl|auktion|haus|firma)\b", clean_v, re.I):
                    tag_actor_kind(aid, "dealer", ev_id)
                cid = add_event(
                    ev_id=ev_id,
                    suffix=f"dhm:{lbl}:{i}",
                    event_kind=event_kind if role in ("seller", "consignor", "intermediary") else "archival_mention",
                    date_words=acq_date,
                    duress=duress,
                    source_order=2 if role != "reported_owner" else 1,
                )
                add_party(event_id=cid, ev_id=ev_id, role=role, written=raw_val, actor_id=aid, idx=i)

    # ---- 4. Commission Rulings & Provenance Reports ----
    elif kind in ("ruling", "report", "commission_ruling"):
        if src_name:
            ev_id = add_evidence("source:issuer", f"{src_name}: {title}")
            aid = ensure_actor("institution", src_name, entity_kind="organization")
            tag_actor_kind(aid, "institution", ev_id)
            cid = add_event(ev_id=ev_id, suffix="ruling:issuer", event_kind="decision", attributed_to=src_name, source_order=1)
            add_party(event_id=cid, ev_id=ev_id, role="issuing_body", written=src_name, actor_id=aid, idx=0)

    # ---- 4b. Getty Knoedler Stock Books (CC0 1.0 — sellers, buyers, previous/post owners) ----
    elif kind == "knoedler":
        sale_date = (fields_by_label.get("sale date") or fields_by_label.get("entry date") or [None])[0]
        for lbl, role, ev_kind, order in (
            ("seller", "seller", "purchase", 2),
            ("buyer", "buyer", "purchase", 3),
            ("previous owner", "reported_owner", "archival_mention", 1),
            ("post owner", "recipient", "transfer", 4),
            ("present institution", "custodian", "archival_mention", 5),
        ):
            for i, raw_val in enumerate(fields_by_label.get(lbl, [])):
                clean_v = _clean_party_label(raw_val)
                if not clean_v or len(clean_v) < 2:
                    continue
                ev_id = add_evidence(f"field:{lbl}[{i}]", raw_val)
                ns = "institution" if role == "custodian" else "party"
                ekind = "organization" if role == "custodian" else "unknown"
                aid = ensure_actor(ns, clean_v, entity_kind=ekind)
                if role == "custodian":
                    tag_actor_kind(aid, "museum", ev_id)
                elif re.search(r"\b(?:knoedler|tooth|galerie|gallery|wildenstein|duveen|durand-ruel|colna|agnew|seligmann|rosenberg)\b", clean_v, re.I):
                    tag_actor_kind(aid, "dealer", ev_id)
                cid = add_event(ev_id=ev_id, suffix=f"kn:{lbl}:{i}", event_kind=ev_kind, date_words=sale_date, source_order=order)
                add_party(event_id=cid, ev_id=ev_id, role=role, written=raw_val, actor_id=aid, idx=i)

    # ---- 4c. Belgian Looted Art (ERR / M-Aktion Western Europe) ----
    elif kind == "belgium_looted":
        for i, raw_own in enumerate(fields_by_label.get("was in possession of", [])):
            clean_o = _clean_party_label(raw_own)
            if not clean_o or len(clean_o) < 2:
                continue
            ev_id = add_evidence(f"field:Was in possession of[{i}]", raw_own)
            aid = ensure_actor("owner", clean_o, entity_kind="person")
            cid = add_event(ev_id=ev_id, suffix=f"be:own:{i}", event_kind="reported_loss", duress="reported", source_order=1)
            add_party(event_id=cid, ev_id=ev_id, role="reported_owner", written=raw_own, actor_id=aid, idx=i)
        for i, raw_acq in enumerate(fields_by_label.get("last known acquirer", [])):
            clean_a = _clean_party_label(raw_acq)
            if not clean_a or len(clean_a) < 2:
                continue
            ev_id = add_evidence(f"field:Last known acquirer[{i}]", raw_acq)
            aid = ensure_actor("agency", clean_a, entity_kind="organization")
            tag_actor_kind(aid, "agency", ev_id)
            cid = add_event(ev_id=ev_id, suffix=f"be:acq:{i}", event_kind="seizure", duress="reported", source_order=2)
            add_party(event_id=cid, ev_id=ev_id, role="recipient", written=raw_acq, actor_id=aid, idx=i)

    # ---- 4d. INHA AGORHA (RAMA Occupied-Paris Art Market, Rothschild, Asian Art Collectors) ----
    elif kind in ("agorha_rama", "agorha_rothschild", "agorha_asian_art"):
        ev_id = add_evidence("agorha:subject", title)
        if kind == "agorha_rama":
            aid = ensure_actor("rama", title, entity_kind="person")
            tag_actor_kind(aid, "dealer", ev_id)
            cid = add_event(ev_id=ev_id, suffix="rama:bio", event_kind="archival_mention", attributed_to="INHA AGORHA (RAMA)", source_order=1)
            add_party(event_id=cid, ev_id=ev_id, role="mentioned", written=title, actor_id=aid, idx=0)
            for idx_a, assoc in enumerate(fields_by_label.get("documented associate", [])[:12]):
                clean_assoc = _clean_party_label(assoc)
                if clean_assoc and len(clean_assoc) >= 2 and clean_assoc.lower() != title.lower():
                    ev_a = add_evidence(f"agorha:personLink[{idx_a}]", f"{title} — {assoc}")
                    a_aid = ensure_actor("rama", clean_assoc, entity_kind="person")
                    c_a = add_event(ev_id=ev_a, suffix=f"rama:link:{idx_a}", event_kind="archival_mention", attributed_to="INHA AGORHA (RAMA)", source_order=2 + idx_a)
                    add_party(event_id=c_a, ev_id=ev_a, role="mentioned", written=clean_assoc, actor_id=a_aid, idx=idx_a)
        elif kind == "agorha_rothschild":
            aid = ensure_actor("collection", "Rothschild collections in French public institutions", entity_kind="group")
            tag_actor_kind(aid, "collection", ev_id)
            cid = add_event(ev_id=ev_id, suffix="roth:coll", event_kind="archival_mention", attributed_to="INHA AGORHA (Rothschild)", source_order=1)
            add_party(event_id=cid, ev_id=ev_id, role="collection", written=title, actor_id=aid, idx=0)
        elif kind == "agorha_asian_art":
            aid = ensure_actor("asian-art", title, entity_kind="person")
            tag_actor_kind(aid, "collection", ev_id)
            cid = add_event(ev_id=ev_id, suffix="asian:bio", event_kind="archival_mention", attributed_to="INHA AGORHA (Asian Art Collectors)", source_order=1)
            add_party(event_id=cid, ev_id=ev_id, role="mentioned", written=title, actor_id=aid, idx=0)

    # ---- 5. ALIU Biographical Index mentions on ANY record (never flat "dealer" or "perpetrator") ----
    for c_idx, chk in enumerate(checks_raw):
        if not isinstance(chk, Mapping) or chk.get("check") != "dealer-named":
            continue
        mentions = chk.get("mentions") if isinstance(chk.get("mentions"), list) else []
        for m_idx, m in enumerate(mentions):
            if not isinstance(m, Mapping):
                continue
            name = str(m.get("name") or "").strip()
            if not name:
                continue
            sentence = str(m.get("sentence") or f"Named in ALIU 1945–46 index: {name}")
            ev_id = add_evidence(f"check:dealer-named[{c_idx}.{m_idx}]", sentence)
            aid = ensure_actor("aliu", name, entity_kind="person")
            tag_actor_kind(aid, "aliu_listed", ev_id)
            cid = add_event(
                ev_id=ev_id,
                suffix=f"aliu:{c_idx}:{m_idx}",
                event_kind="archival_mention",
                date_words=str(m.get("year") or "") or None,
                attributed_to="US OSS ALIU 1945–46 Biographical Index",
                source_order=20 + m_idx,
            )
            add_party(event_id=cid, ev_id=ev_id, role="mentioned", written=name, actor_id=aid, idx=m_idx)

    return {
        "evidence": evidence,
        "actors": list(actors.values()),
        "actor_kinds": list(actor_kinds.values()),
        "events": events,
        "subjects": subjects,
        "parties": parties,
    }


def query_actor_network_pg(
    pool: Any,
    *,
    source: str = "",
    role: str = "",
    event_kind: str = "",
    q: str = "",
    focus: str = "",
    limit: int = 60,
) -> dict[str, Any]:
    """Query source-attributed actors, co-documented links, and focused event trails from PostgreSQL."""
    cache_key = (source, role, event_kind, q.lower(), focus, limit)
    now = time.monotonic()
    with _ACTOR_NET_LOCK:
        hit = _ACTOR_NET_CACHE.get(cache_key)
        if hit is not None and (now - hit[0]) < _ACTOR_NET_TTL:
            return hit[1]
        key_lock = _ACTOR_NET_INFLIGHT.setdefault(cache_key, threading.Lock())
        if len(_ACTOR_NET_INFLIGHT) > 256:
            _ACTOR_NET_INFLIGHT.clear()
            _ACTOR_NET_INFLIGHT[cache_key] = key_lock

    with key_lock:
        now = time.monotonic()
        with _ACTOR_NET_LOCK:
            hit = _ACTOR_NET_CACHE.get(cache_key)
            if hit is not None and (now - hit[0]) < _ACTOR_NET_TTL:
                return hit[1]
        return _query_actor_network_pg_uncached(
            pool,
            cache_key=cache_key,
            source=source,
            role=role,
            event_kind=event_kind,
            q=q,
            focus=focus,
            limit=limit,
        )


def _query_actor_network_pg_uncached(
    pool: Any,
    *,
    cache_key: tuple[Any, ...],
    source: str,
    role: str,
    event_kind: str,
    q: str,
    focus: str,
    limit: int,
) -> dict[str, Any]:

    clauses = ["ce.graph_public = TRUE", "ep.actor_id IS NOT NULL", "a.label NOT ILIKE %s"]
    params: list[Any] = ["%street address withheld%"]
    if source:
        clauses.append("ce.source_family = %s")
        params.append(source)
    if role:
        clauses.append("ep.role = %s")
        params.append(role)
    if event_kind:
        clauses.append("ec.kind = %s")
        params.append(event_kind)
    if q:
        clauses.append("a.label ILIKE %s")
        params.append(f"%{q}%")
    where = " AND ".join(clauses)

    with pool.connection() as conn:
        actor_rows = conn.execute(
            f"""
            SELECT a.id, a.label, a.entity_kind,
                   count(DISTINCT ce.record_id) AS record_count,
                   count(DISTINCT ec.id) AS event_count,
                   array_agg(DISTINCT ep.role) AS roles,
                   array_agg(DISTINCT ce.source_family) AS sources,
                   coalesce(
                       (SELECT array_agg(DISTINCT ak.kind) FROM verso_serve.actor_kinds ak WHERE ak.actor_id = a.id),
                       ARRAY[]::text[]
                   ) AS kinds
            FROM verso_serve.event_parties ep
            JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
            JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
            JOIN verso_serve.actors a ON a.id = ep.actor_id
            WHERE {where}
            GROUP BY a.id, a.label, a.entity_kind
            ORDER BY record_count DESC, event_count DESC, a.label
            LIMIT %s
            """,
            params + [limit],
        ).fetchall()

        actors_by_id = {
            r["id"]: {
                "id": r["id"],
                "label": r["label"],
                "entity_kind": r["entity_kind"],
                "kinds": list(r["kinds"] or []),
                "record_count": int(r["record_count"]),
                "event_count": int(r["event_count"]),
                "roles": sorted(set(r["roles"] or [])),
                "sources": sorted(set(r["sources"] or [])),
            }
            for r in actor_rows
        }

        focus_actor = None
        focus_events: list[dict[str, Any]] = []
        if focus:
            fa = conn.execute(
                """
                SELECT a.id, a.label, a.entity_kind,
                       count(DISTINCT ce.record_id) AS record_count,
                       count(DISTINCT ec.id) AS event_count,
                       array_agg(DISTINCT ep.role) AS roles,
                       array_agg(DISTINCT ce.source_family) AS sources,
                       coalesce(
                           (SELECT array_agg(DISTINCT ak.kind) FROM verso_serve.actor_kinds ak WHERE ak.actor_id = a.id),
                           ARRAY[]::text[]
                       ) AS kinds
                FROM verso_serve.actors a
                JOIN verso_serve.event_parties ep ON ep.actor_id = a.id
                JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
                JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
                WHERE a.id = %s AND ce.graph_public = TRUE
                GROUP BY a.id, a.label, a.entity_kind
                """,
                (focus,),
            ).fetchone()
            if fa:
                focus_actor = {
                    "id": fa["id"],
                    "label": fa["label"],
                    "entity_kind": fa["entity_kind"],
                    "kinds": list(fa["kinds"] or []),
                    "record_count": int(fa["record_count"]),
                    "event_count": int(fa["event_count"]),
                    "roles": sorted(set(fa["roles"] or [])),
                    "sources": sorted(set(fa["sources"] or [])),
                }
                actors_by_id.setdefault(fa["id"], focus_actor)

                ev_rows = conn.execute(
                    """
                    SELECT ec.id AS event_id, ce.record_id, coalesce(r.title, ce.record_id) AS record_title,
                           ce.source_family, ec.kind, ec.stance, ec.duress, ec.attributed_to,
                           ec.date_words, ep.role, ep.written,
                           coalesce(es.description, '') AS subject, coalesce(es.unit, 'object') AS unit,
                           coalesce(ce.public_excerpt, '') AS excerpt
                    FROM verso_serve.event_parties ep
                    JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
                    JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
                    LEFT JOIN verso_serve.event_subjects es ON es.event_id = ec.id AND es.subject_key = coalesce(ep.subject_key, 'primary')
                    LEFT JOIN verso_serve.records r ON r.id = ce.record_id
                    WHERE ep.actor_id = %s AND ce.graph_public = TRUE
                    ORDER BY ec.y0 NULLS LAST, ec.source_order, ce.record_id
                    LIMIT 60
                    """,
                    (focus,),
                ).fetchall()
                focus_events = [dict(r) for r in ev_rows]

        # Co-documented actor links (strictly phrased as "Named on the same archival records")
        actor_ids = list(actors_by_id.keys())
        edges: list[dict[str, Any]] = []
        if actor_ids:
            if focus:
                edge_rows = conn.execute(
                    """
                    WITH focus_recs AS (
                        SELECT DISTINCT ce.record_id
                        FROM verso_serve.event_parties ep
                        JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
                        JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
                        WHERE ep.actor_id = %s AND ce.graph_public = TRUE
                    ),
                    neighbors AS (
                        SELECT ep.actor_id AS other_id, ce.record_id
                        FROM focus_recs fr
                        JOIN verso_serve.claim_evidence ce ON ce.record_id = fr.record_id AND ce.graph_public = TRUE
                        JOIN verso_serve.event_claims ec ON ec.evidence_id = ce.id
                        JOIN verso_serve.event_parties ep ON ep.event_id = ec.id
                        WHERE ep.actor_id IS NOT NULL AND ep.actor_id <> %s
                    )
                    SELECT %s AS src, other_id AS dst, count(DISTINCT record_id) AS record_count,
                           (array_agg(DISTINCT record_id ORDER BY record_id))[1:5] AS sample_records
                    FROM neighbors
                    GROUP BY other_id
                    ORDER BY record_count DESC, other_id
                    LIMIT 40
                    """,
                    (focus, focus, focus),
                ).fetchall()
                # Ensure neighbor actors are present in actors_by_id
                missing_n = [r["dst"] for r in edge_rows if r["dst"] not in actors_by_id]
                if missing_n:
                    for nr in conn.execute(
                        """
                        SELECT a.id, a.label, a.entity_kind,
                               count(DISTINCT ce.record_id) AS record_count,
                               count(DISTINCT ec.id) AS event_count,
                               array_agg(DISTINCT ep.role) AS roles,
                               array_agg(DISTINCT ce.source_family) AS sources
                        FROM verso_serve.actors a
                        JOIN verso_serve.event_parties ep ON ep.actor_id = a.id
                        JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
                        JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
                        WHERE a.id = ANY(%s) AND ce.graph_public = TRUE
                        GROUP BY a.id, a.label, a.entity_kind
                        """,
                        (missing_n,),
                    ).fetchall():
                        actors_by_id[nr["id"]] = {
                            "id": nr["id"],
                            "label": nr["label"],
                            "entity_kind": nr["entity_kind"],
                            "kinds": [],
                            "record_count": int(nr["record_count"]),
                            "event_count": int(nr["event_count"]),
                            "roles": sorted(set(nr["roles"] or [])),
                            "sources": sorted(set(nr["sources"] or [])),
                        }
            else:
                edge_rows = conn.execute(
                    f"""
                    WITH rec_actors AS (
                        SELECT DISTINCT ce.record_id, ep.actor_id
                        FROM verso_serve.event_parties ep
                        JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
                        JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
                        JOIN verso_serve.actors a ON a.id = ep.actor_id
                        WHERE {where} AND ep.actor_id = ANY(%s)
                    )
                    SELECT a.actor_id AS src, b.actor_id AS dst, count(*) AS record_count,
                           (array_agg(a.record_id ORDER BY a.record_id))[1:5] AS sample_records
                    FROM rec_actors a
                    JOIN rec_actors b ON a.record_id = b.record_id AND a.actor_id < b.actor_id
                    GROUP BY a.actor_id, b.actor_id
                    ORDER BY record_count DESC, src, dst
                    LIMIT %s
                    """,
                    params + [actor_ids, limit * 2],
                ).fetchall()

            for e in edge_rows:
                edges.append({
                    "source": e["src"],
                    "target": e["dst"],
                    "relation": "co_documented_on_records",
                    "label": "Named on the same archival records",
                    "record_count": int(e["record_count"]),
                    "sample_records": list(e["sample_records"] or []),
                })

        tot_row = conn.execute(
            f"""
            SELECT count(DISTINCT ce.record_id) AS rec_n, count(DISTINCT ec.id) AS ev_n
            FROM verso_serve.event_parties ep
            JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
            JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
            JOIN verso_serve.actors a ON a.id = ep.actor_id
            WHERE {where}
            """,
            params,
        ).fetchone()

    actors_out = sorted(actors_by_id.values(), key=lambda a: (-a["record_count"], -a["event_count"], a["label"]))
    res = {
        "actors": actors_out,
        "edges": edges,
        "focus_actor": focus_actor,
        "focus_events": focus_events,
        "summary": {
            "actors": len(actors_out),
            "edges": len(edges),
            "records": int(tot_row["rec_n"]) if tot_row else 0,
            "events": int(tot_row["ev_n"]) if tot_row else 0,
            "disclaimer": ACTOR_NETWORK_DISCLAIMER,
        },
    }
    with _ACTOR_NET_LOCK:
        if len(_ACTOR_NET_CACHE) >= 64:
            _ACTOR_NET_CACHE.clear()
        _ACTOR_NET_CACHE[cache_key] = (time.monotonic(), res)
    return res


def query_actor_network_sqlite(
    record_store: Any,
    *,
    source: str = "",
    role: str = "",
    event_kind: str = "",
    q: str = "",
    focus: str = "",
    limit: int = 60,
) -> dict[str, Any]:
    """SQLite fallback for demo/local dev mode: extracts claims on the fly over demo records."""
    if not record_store.available():
        return {
            "actors": [],
            "edges": [],
            "focus_actor": None,
            "focus_events": [],
            "summary": {"actors": 0, "edges": 0, "records": 0, "events": 0, "disclaimer": ACTOR_NETWORK_DISCLAIMER},
        }
    con = record_store.db()
    rows = con.execute("SELECT body FROM records LIMIT 2000").fetchall()

    actors_meta: dict[str, dict[str, Any]] = {}
    actor_kinds_map: dict[str, set[str]] = collections.defaultdict(set)
    actor_recs: dict[str, set[str]] = collections.defaultdict(set)
    actor_evs: dict[str, set[str]] = collections.defaultdict(set)
    actor_roles: dict[str, set[str]] = collections.defaultdict(set)
    actor_sources: dict[str, set[str]] = collections.defaultdict(set)
    rec_to_actors: dict[str, set[str]] = collections.defaultdict(set)
    focus_events: list[dict[str, Any]] = []
    matched_recs: set[str] = set()
    matched_evs: set[str] = set()
    ql = q.strip().lower()

    for r in rows:
        body = json.loads(r["body"])
        if source and body.get("kind") != source:
            continue
        bundle = extract_record_claims(body)
        ev_by_id = {e["id"]: e for e in bundle["evidence"]}
        clm_by_id = {c["id"]: c for c in bundle["events"]}
        sub_by_ev = {s["event_id"]: s for s in bundle["subjects"]}
        for a in bundle["actors"]:
            actors_meta.setdefault(a["id"], a)
        for ak in bundle["actor_kinds"]:
            actor_kinds_map[ak["actor_id"]].add(ak["kind"])
        for p in bundle["parties"]:
            aid = p.get("actor_id")
            if not aid:
                continue
            clm = clm_by_id[p["event_id"]]
            ev = ev_by_id[clm["evidence_id"]]
            if role and p["role"] != role:
                continue
            if event_kind and clm["kind"] != event_kind:
                continue
            if ql and ql not in actors_meta[aid]["label"].lower() and aid != focus:
                continue
            matched_recs.add(ev["record_id"])
            matched_evs.add(clm["id"])
            actor_recs[aid].add(ev["record_id"])
            actor_evs[aid].add(clm["id"])
            actor_roles[aid].add(p["role"])
            actor_sources[aid].add(ev["source_family"])
            rec_to_actors[ev["record_id"]].add(aid)
            if focus and aid == focus:
                sub = sub_by_ev.get(clm["id"], {})
                focus_events.append({
                    "event_id": clm["id"],
                    "record_id": ev["record_id"],
                    "record_title": body.get("title") or ev["record_id"],
                    "source_family": ev["source_family"],
                    "kind": clm["kind"],
                    "stance": clm["stance"],
                    "duress": clm["duress"],
                    "attributed_to": clm["attributed_to"],
                    "date_words": clm["date_words"],
                    "role": p["role"],
                    "written": p["written"],
                    "subject": sub.get("description", ""),
                    "unit": sub.get("unit", "object"),
                    "excerpt": ev.get("public_excerpt") or "",
                })

    actors_out = [
        {
            "id": aid,
            "label": actors_meta[aid]["label"],
            "entity_kind": actors_meta[aid]["entity_kind"],
            "kinds": sorted(actor_kinds_map.get(aid, ())),
            "record_count": len(actor_recs[aid]),
            "event_count": len(actor_evs[aid]),
            "roles": sorted(actor_roles[aid]),
            "sources": sorted(actor_sources[aid]),
        }
        for aid in actor_recs
    ]
    actors_out.sort(key=lambda a: (-a["record_count"], -a["event_count"], a["label"]))
    kept = actors_out[:limit]
    kept_ids = {a["id"] for a in kept}
    if focus and focus in actor_recs and focus not in kept_ids:
        kept.append(next(a for a in actors_out if a["id"] == focus))
        kept_ids.add(focus)

    pair_recs: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for rid, aids in rec_to_actors.items():
        s_aids = sorted(a for a in aids if a in kept_ids)
        for i in range(len(s_aids)):
            for j in range(i + 1, len(s_aids)):
                if focus and s_aids[i] != focus and s_aids[j] != focus:
                    continue
                pair_recs[(s_aids[i], s_aids[j])].append(rid)

    edges = [
        {
            "source": src,
            "target": dst,
            "relation": "co_documented_on_records",
            "label": "Named on the same archival records",
            "record_count": len(set(rids)),
            "sample_records": sorted(set(rids))[:5],
        }
        for (src, dst), rids in sorted(pair_recs.items(), key=lambda kv: (-len(set(kv[1])), kv[0]))[: limit * 2]
    ]
    focus_actor = next((a for a in kept if a["id"] == focus), None) if focus else None
    return {
        "actors": kept,
        "edges": edges,
        "focus_actor": focus_actor,
        "focus_events": focus_events[:60],
        "summary": {
            "actors": len(kept),
            "edges": len(edges),
            "records": len(matched_recs),
            "events": len(matched_evs),
            "disclaimer": ACTOR_NETWORK_DISCLAIMER,
        },
    }


def query_actor_dossier_pg(pool: Any, actor_id: str, *, limit: int = 80) -> dict[str, Any] | None:
    """Return a rich, source-attributed dossier for one actor (dealer, collector, or agency)."""
    aid = (actor_id or "").strip()
    if not aid:
        return None
    ckey = (aid, limit)
    now = time.monotonic()
    with _ACTOR_DOSSIER_LOCK:
        cached = _ACTOR_DOSSIER_CACHE.get(ckey)
        if cached is not None and now - cached[0] < _ACTOR_DOSSIER_TTL:
            _ACTOR_DOSSIER_CACHE.move_to_end(ckey)
            return cached[1]
        key_lock = _ACTOR_DOSSIER_INFLIGHT.setdefault(ckey, threading.Lock())
        if len(_ACTOR_DOSSIER_INFLIGHT) > 512:
            _ACTOR_DOSSIER_INFLIGHT.clear()
            _ACTOR_DOSSIER_INFLIGHT[ckey] = key_lock

    with key_lock:
        now = time.monotonic()
        with _ACTOR_DOSSIER_LOCK:
            cached = _ACTOR_DOSSIER_CACHE.get(ckey)
            if cached is not None and now - cached[0] < _ACTOR_DOSSIER_TTL:
                _ACTOR_DOSSIER_CACHE.move_to_end(ckey)
                return cached[1]
        res = _query_actor_dossier_pg_uncached(pool, aid, limit=limit)
        with _ACTOR_DOSSIER_LOCK:
            _ACTOR_DOSSIER_CACHE[ckey] = (time.monotonic(), res)
            _ACTOR_DOSSIER_CACHE.move_to_end(ckey)
            while len(_ACTOR_DOSSIER_CACHE) > 256:
                _ACTOR_DOSSIER_CACHE.popitem(last=False)
        return res


def _query_actor_dossier_pg_uncached(pool: Any, aid: str, *, limit: int = 80) -> dict[str, Any] | None:
    with pool.connection() as conn:
        actor = conn.execute(
            "SELECT id, label, entity_kind FROM verso_serve.actors WHERE id = %s",
            (aid,),
        ).fetchone()
        if not actor:
            return None

        kinds = [
            str(r["kind"])
            for r in conn.execute(
                "SELECT DISTINCT kind FROM verso_serve.actor_kinds WHERE actor_id = %s ORDER BY kind",
                (aid,),
            ).fetchall()
        ]

        # Canonical authority links (ULAN, GND, VIAF, Wikidata, ALIU)
        auth_rows = conn.execute(
            """
            SELECT al.scheme, al.external_id, al.basis, al.evidence_uri, al.review_state, al.explanation,
                   a.preferred_label, a.canonical_uri, a.rights
            FROM verso_serve.authority_links al
            LEFT JOIN verso_serve.authorities a
              ON a.scheme = al.scheme AND a.external_id = al.external_id
            WHERE al.actor_id = %s AND al.review_state <> 'rejected'
            ORDER BY al.scheme, al.external_id
            """,
            (aid,),
        ).fetchall()
        authorities = [
            {
                "scheme": str(r["scheme"]),
                "external_id": str(r["external_id"]),
                "label": str(r["preferred_label"] or r["external_id"]),
                "uri": str(r["canonical_uri"] or r["evidence_uri"] or ""),
                "basis": str(r["basis"] or ""),
                "review_state": str(r["review_state"] or "verified"),
                "explanation": str(r["explanation"] or ""),
            }
            for r in auth_rows
        ]

        # Summary aggregates over all events & records naming this actor
        agg = conn.execute(
            """
            SELECT
                count(DISTINCT ep.event_id) AS claim_count,
                count(DISTINCT ce.record_id) AS record_count,
                min(ec.y0) AS first_year,
                max(coalesce(ec.y1, ec.y0)) AS last_year
            FROM verso_serve.event_parties ep
            JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
            JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
            WHERE ep.actor_id = %s
            """,
            (aid,),
        ).fetchone()

        by_event_kind = {
            str(r["kind"]): int(r["n"])
            for r in conn.execute(
                """
                SELECT ec.kind, count(DISTINCT ec.id) AS n
                FROM verso_serve.event_parties ep
                JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
                WHERE ep.actor_id = %s
                GROUP BY ec.kind ORDER BY n DESC, ec.kind
                """,
                (aid,),
            ).fetchall()
        }
        by_role = {
            str(r["role"]): int(r["n"])
            for r in conn.execute(
                """
                SELECT ep.role, count(DISTINCT ep.event_id) AS n
                FROM verso_serve.event_parties ep
                WHERE ep.actor_id = %s
                GROUP BY ep.role ORDER BY n DESC, ep.role
                """,
                (aid,),
            ).fetchall()
        }
        by_duress = {
            str(r["duress"]): int(r["n"])
            for r in conn.execute(
                """
                SELECT ec.duress, count(DISTINCT ec.id) AS n
                FROM verso_serve.event_parties ep
                JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
                WHERE ep.actor_id = %s
                GROUP BY ec.duress ORDER BY n DESC, ec.duress
                """,
                (aid,),
            ).fetchall()
        }

        # Chronological source-attributed event timeline
        ev_rows = conn.execute(
            """
            SELECT ec.id AS event_id, ec.kind, ec.stance, ec.duress, ec.attributed_to,
                   ec.date_words, ec.y0, ec.y1,
                   ep.role, ep.written,
                   ce.record_id, ce.source_family, ce.public_excerpt,
                   r.title AS record_title, r.artist AS record_artist,
                   r.kind AS record_kind, r.kind_label AS record_kind_label, r.picture_file
            FROM verso_serve.event_parties ep
            JOIN verso_serve.event_claims ec ON ec.id = ep.event_id
            JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
            LEFT JOIN verso_serve.records r ON r.id = ce.record_id
            WHERE ep.actor_id = %s
            ORDER BY ec.y0 NULLS LAST, ec.y1 NULLS LAST, ce.record_id, ec.source_order
            LIMIT %s
            """,
            (aid, max(1, min(limit, 200))),
        ).fetchall()
        timeline = [
            {
                "event_id": str(r["event_id"]),
                "kind": str(r["kind"]),
                "stance": str(r["stance"]),
                "duress": str(r["duress"]),
                "attributed_to": str(r["attributed_to"] or ""),
                "date_words": r["date_words"] or "",
                "y0": r["y0"],
                "y1": r["y1"],
                "role": str(r["role"]),
                "written": str(r["written"] or ""),
                "record_id": str(r["record_id"]),
                "source_family": str(r["source_family"] or ""),
                "record_title": str(r["record_title"] or r["record_id"]),
                "record_artist": str(r["record_artist"] or ""),
                "record_kind": str(r["record_kind"] or r["source_family"] or ""),
                "record_kind_label": str(r["record_kind_label"] or r["source_family"] or ""),
                "picture_file": str(r["picture_file"] or ""),
                "excerpt": str(r["public_excerpt"] or ""),
            }
            for r in ev_rows
        ]

        # Co-occurring actors sharing records with this actor
        co_rows = conn.execute(
            """
            WITH my_recs AS (
                SELECT DISTINCT ce.record_id
                FROM verso_serve.event_parties ep
                JOIN verso_serve.claim_evidence ce ON ce.id = ep.evidence_id
                WHERE ep.actor_id = %s
                LIMIT 2000
            )
            SELECT a2.id, a2.label, a2.entity_kind, count(DISTINCT ce2.record_id) AS shared_records
            FROM my_recs mr
            JOIN verso_serve.claim_evidence ce2 ON ce2.record_id = mr.record_id
            JOIN verso_serve.event_parties ep2 ON ep2.evidence_id = ce2.id
            JOIN verso_serve.actors a2 ON a2.id = ep2.actor_id
            WHERE ep2.actor_id IS NOT NULL AND ep2.actor_id <> %s
            GROUP BY a2.id, a2.label, a2.entity_kind
            ORDER BY shared_records DESC, a2.label
            LIMIT 20
            """,
            (aid, aid),
        ).fetchall()
        co_actors = [
            {
                "id": str(r["id"]),
                "label": str(r["label"]),
                "entity_kind": str(r["entity_kind"] or "unknown"),
                "shared_records": int(r["shared_records"]),
            }
            for r in co_rows
        ]

        # Places linked to this actor's records (via event_parties.place_id or stops)
        pl_rows = conn.execute(
            """
            WITH my_recs AS (
                SELECT DISTINCT ce.record_id
                FROM verso_serve.event_parties ep
                JOIN verso_serve.claim_evidence ce ON ce.id = ep.evidence_id
                WHERE ep.actor_id = %s
                LIMIT 2000
            )
            SELECT p.id, p.name, p.kind, p.country, count(DISTINCT s.record_id) AS records
            FROM my_recs mr
            JOIN verso_serve.stops s ON s.record_id = mr.record_id
            JOIN verso_serve.places p ON p.id = s.place_id
            WHERE s.status = 'placed' AND s.place_id IS NOT NULL
            GROUP BY p.id, p.name, p.kind, p.country
            ORDER BY records DESC, p.name
            LIMIT 20
            """,
            (aid,),
        ).fetchall()
        places = [
            {
                "id": str(r["id"]),
                "name": str(r["name"]),
                "kind": str(r["kind"] or ""),
                "country": str(r["country"] or ""),
                "records": int(r["records"]),
            }
            for r in pl_rows
        ]

        # Attributed works/records (illustrated & multi-source first)
        rec_rows = conn.execute(
            """
            WITH my_recs AS (
                SELECT DISTINCT ce.record_id
                FROM verso_serve.event_parties ep
                JOIN verso_serve.claim_evidence ce ON ce.id = ep.evidence_id
                WHERE ep.actor_id = %s
            )
            SELECT r.id, r.title, r.artist, r.kind, r.kind_label, r.has_image, r.picture_file
            FROM my_recs mr
            JOIN verso_serve.records r ON r.id = mr.record_id
            ORDER BY r.has_image DESC, r.title, r.id
            LIMIT 48
            """,
            (aid,),
        ).fetchall()
        works_out = [
            {
                "id": str(r["id"]),
                "title": str(r["title"] or r["id"]),
                "artist": str(r["artist"] or ""),
                "kind": str(r["kind"] or ""),
                "kind_label": str(r["kind_label"] or r["kind"] or ""),
                "picture": str(r["picture_file"] or "") or None,
            }
            for r in rec_rows
        ]

        # Related variant actor records sharing the same normalized label (e.g. aliu vs rama vs custodian)
        variants = [
            {"id": str(r["id"]), "label": str(r["label"]), "entity_kind": str(r["entity_kind"] or "unknown")}
            for r in conn.execute(
                """
                SELECT id, label, entity_kind
                FROM verso_serve.actors
                WHERE id <> %s AND lower(label) = lower(%s)
                ORDER BY id LIMIT 8
                """,
                (aid, str(actor["label"])),
            ).fetchall()
        ]

    aliu_listed = "aliu_listed" in kinds or aid.startswith("actor:aliu:")
    return {
        "actor": {
            "id": str(actor["id"]),
            "label": str(actor["label"]),
            "entity_kind": str(actor["entity_kind"] or "unknown"),
            "kinds": kinds,
            "aliu_listed": aliu_listed,
            "aliu_notice": (
                "Named in the 1945–46 US Art Looting Investigation Unit (ALIU) Final Report index. "
                "This is a research lead only, never a legal finding of wrongdoing."
                if aliu_listed
                else None
            ),
            "disclaimer": ACTOR_NETWORK_DISCLAIMER,
        },
        "authorities": authorities,
        "variants": variants,
        "stats": {
            "claims": int(agg["claim_count"]) if agg else 0,
            "records": int(agg["record_count"]) if agg else 0,
            "places": len(places),
            "co_actors": len(co_actors),
            "first_year": agg["first_year"] if agg else None,
            "last_year": agg["last_year"] if agg else None,
            "by_event_kind": by_event_kind,
            "by_role": by_role,
            "by_duress": by_duress,
        },
        "timeline": timeline,
        "co_actors": co_actors,
        "places": places,
        "works": works_out,
    }


def resolve_actor_citations_pg(pool: Any, missing_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Resolve unresolved Ask citation IDs (``actor:*`` or collector/authority graph nodes like
    ``provrec:rkd_collector:2534``) to clickable ``verso_serve.actors`` dossiers."""
    if not missing_ids:
        return {}
    out: dict[str, dict[str, Any]] = {}
    with pool.connection() as conn:
        # 1. Direct actor:* IDs
        direct_aids = [m for m in missing_ids if m.startswith("actor:")]
        if direct_aids:
            for r in conn.execute(
                "SELECT id, label, entity_kind FROM verso_serve.actors WHERE id = ANY(%s)",
                (direct_aids,),
            ).fetchall():
                out[str(r["id"])] = {
                    "actor": str(r["id"]),
                    "title": str(r["label"]),
                    "artist": "",
                    "kind": "actor",
                }

        # 2. Collector/authority graph nodes (e.g. provrec:rkd_collector:2534) via Akmon Chronos node label -> actors
        rem = [m for m in missing_ids if m not in out]
        if not rem:
            return out
        node_tbl_row = conn.execute(
            """
            SELECT tablename FROM pg_tables
            WHERE schemaname = 'public'
              AND tablename ~ '^_chronos_.*_okg_graph_nodes_[0-9a-f]+$'
            ORDER BY tablename DESC LIMIT 1
            """
        ).fetchone()
        if not node_tbl_row or not node_tbl_row["tablename"]:
            return out
        ntbl = str(node_tbl_row["tablename"])
        lookup_ids = list(dict.fromkeys(rem + [f"provrec:{m}" for m in rem if not m.startswith("provrec:")]))
        node_rows = conn.execute(
            f"""
            SELECT DISTINCT ON (node_id) node_id, attrs
            FROM public.{ntbl}
            WHERE deleted = FALSE AND node_id = ANY(%s)
            """,
            (lookup_ids,),
        ).fetchall()
        by_node = {str(r["node_id"]): r for r in node_rows}
        for orig in rem:
            nr = by_node.get(orig) or by_node.get(f"provrec:{orig}")
            if not nr:
                continue
            attrs = nr["attrs"] if isinstance(nr["attrs"], dict) else {}
            direct_aid = str(attrs.get("source_actor_id") or "").strip()
            raw_lbl = str(
                attrs.get("canonical_name")
                or attrs.get("title")
                or attrs.get("name")
                or attrs.get("label")
                or ""
            ).strip()
            if direct_aid:
                arow_direct = conn.execute(
                    "SELECT id, label FROM verso_serve.actors WHERE id = %s",
                    (direct_aid,),
                ).fetchone()
                if arow_direct:
                    out[orig] = {
                        "actor": str(arow_direct["id"]),
                        "title": str(arow_direct["label"]),
                        "artist": "",
                        "kind": "actor",
                    }
                    continue
            if not raw_lbl:
                continue
            # Try exact actor match first, then flipped "Last, First" <-> "First Last"
            cands = [raw_lbl]
            if "," in raw_lbl:
                parts = [p.strip() for p in raw_lbl.split(",", 1)]
                if len(parts) == 2 and parts[0] and parts[1]:
                    cands.append(f"{parts[1]} {parts[0]}")
            arow = conn.execute(
                """
                SELECT a.id, a.label, count(DISTINCT ep.event_id) AS claims
                FROM verso_serve.actors a
                LEFT JOIN verso_serve.event_parties ep ON ep.actor_id = a.id
                WHERE lower(a.label) = ANY(%s)
                GROUP BY a.id, a.label
                ORDER BY claims DESC, a.id
                LIMIT 1
                """,
                ([c.lower() for c in cands],),
            ).fetchone()
            if arow:
                out[orig] = {
                    "actor": str(arow["id"]),
                    "title": str(arow["label"]),
                    "artist": "",
                    "kind": "actor",
                    "part": "collector / authority",
                }
    return out
