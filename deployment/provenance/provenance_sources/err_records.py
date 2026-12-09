"""Read the saved ERR Jeu de Paume card pages and the National Archives ERR album records. No
database and no network.

* ``err-card:<CardId>``: one card page (``err_card``). Only pages the fetch's ``index.jsonl`` lists
  with status 200 are read, and each page's SHA-256 must equal the index's, so a page still being
  written, or rewritten since, is left out and counted. Another lane's fetch may still add pages:
  a run reads what the index lists when it is read, and the index is the file whose hash names it.
* ``nara-err-album:<naId>``: one National Archives catalogue record of an ERR or Hitler album
  (``nara_err_album``), kept whole as the catalogue serves it.

The card fields are read as the site labels them, word for word, with tags removed. Nothing here
says who owned a work: the site's own disclaimer goes with every card.
"""
from __future__ import annotations

import collections
import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional

INDEX = "records/err/index.jsonl"
PAGES = "records/err/raw"
ALBUM_FILES = ("records/err_albums_mmf.jsonl", "records/err_albums_rg_238.jsonl")
ALBUMS_ISSUED = "2026-11-05T00:00:00Z"

#: records/err/README.txt, as held.
ERR_TERMS = ("ERR Jeu de Paume database (Claims Conference and USHMM). Terms: site is silent on reuse and automated "
             "access; robots.txt is 404. No licence stated. Image rights follow the holding archive named on each card.")
#: The first sentence of records/err/DISCLAIMER.txt, the site's disclaimer page.
ERR_DISCLAIMER = ("The Claims Conference and the United States Holocaust Memorial Museum make no representation as to its "
                  "accuracy or completeness and the Database should not be relied upon or used as proof, legal or "
                  "equitable, as to current or past ownership of the items described within. (records/err/DISCLAIMER.txt)")
ALBUM_TERMS = "US National Archives catalogue record; its own useRestriction and accessRestriction fields are kept"

#: The site's field labels, without the colon or question mark, and the name each is stored under.
SIMPLE = {"Inventory No.": "inventory_number", "Artist": "artist", "Medium": "medium", "Title": "title",
          "Description": "description", "Literature": "literature",
          "Provenance and Comments": "provenance_comments", "Archival Sources": "archival_sources",
          "Measurements": "measurements", "Framed": "framed", "Signed": "signed",
          "Slated for destruction": "slated_for_destruction", "Intake place": "intake_place",
          "Intake date": "intake_date", "Munich No.": "munich_no", "Linz No.": "linz_no",
          "Aussee No.": "aussee_no", "Restituted": "restituted", "Restitution date": "restitution_date"}
_ROW = re.compile(r'(?s)<th class="view">([^<]*?)</th>\s*<td>(.*?)</td>\s*</tr>')
_CREDIT = re.compile(r'<td style="padding: 0 0 0 3px;">(.*?)</td>')


class ErrError(ValueError):
    """A file that cannot be read as this module expects."""


def fetched(text: Any) -> str:
    """The index's fetch time as a UTC instant to the second: ``2026-11-06T20:00:31Z``."""
    try:
        when = datetime.fromisoformat(str(text))
    except ValueError:
        raise ErrError(f"an ERR fetch time that is not a time: {text!r}") from None
    if when.tzinfo is None:
        raise ErrError(f"an ERR fetch time with no zone: {text!r}")
    return when.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean(text: str) -> str:
    """A cell's words: line breaks kept, tags removed, entities decoded, spaces closed up."""
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text)).replace("\xa0", " ")
    return "\n".join(re.sub(r"[ \t\r]+", " ", line).strip() for line in text.split("\n")).strip()


def parse_card(page: str) -> dict[str, Any]:
    """The labelled fields of one card page. A label seen twice, or one not in ``SIMPLE``, goes to
    ``other_fields`` as [label, words], so no field is dropped."""
    out: dict[str, Any] = {
        "owners": [], "owner_ids": [], "owner_entries": [],
        "collections": [], "collection_ids": [], "collection_entries": [],
        "transfers": [], "repatriations": [],
    }
    other: list[list[str]] = []
    for label, cell in _ROW.findall(page):
        key = label.strip().rstrip(":?").strip()
        if key == "Images":
            continue
        words = clean(cell)
        if key == "Owner":
            ids = re.findall(r"ownerid=(\d+)", cell)
            out["owners"].append(words)
            out["owner_ids"] += ids
            out["owner_entries"].append({"label": words, "id": ids[0] if len(ids) == 1 else None, "ids": ids})
        elif key == "Collection":
            ids = re.findall(r"collectionid=(\d+)", cell)
            out["collections"].append(words)
            out["collection_ids"] += ids
            out["collection_entries"].append({"label": words, "id": ids[0] if len(ids) == 1 else None, "ids": ids})
        elif key == "Transfer place":
            out["transfers"].append({"place": words, "date": None})
        elif key == "Transfer date":
            if out["transfers"] and out["transfers"][-1]["date"] is None:
                out["transfers"][-1]["date"] = words
            else:
                out["transfers"].append({"place": None, "date": words})
        elif key.startswith("Repatriated"):
            out["repatriations"].append({"to": key.replace("Repatriated to", "").strip(), "value": words, "date": None})
        elif key == "Repatriation date":
            if out["repatriations"] and out["repatriations"][-1]["date"] is None:
                out["repatriations"][-1]["date"] = words
            else:
                out["repatriations"].append({"to": None, "value": None, "date": words})
        elif key in SIMPLE and SIMPLE[key] not in out:
            out[SIMPLE[key]] = words
        else:
            other.append([key, words])
    out["other_fields"] = other
    out["image_credits"] = list(dict.fromkeys(clean(x) for x in _CREDIT.findall(page)))
    return {k: v for k, v in out.items() if v not in ("", [], None)}


def index_rows(data: bytes, counts: collections.Counter) -> dict[str, Mapping[str, Any]]:
    """CardId -> its index row, for rows with status 200 the fetch marked valid. A last line the
    fetch was still writing is left out and counted; a broken line elsewhere stops the read."""
    lines = data.split(b"\n")
    out: dict[str, Mapping[str, Any]] = {}
    for n, line in enumerate(lines):
        if not line.strip():
            continue
        counts["err_index_rows_read"] += 1
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            if n == len(lines) - 1:
                counts["err_index_rows_left_out_last_line_incomplete"] += 1
                continue
            raise ErrError(f"a broken line in the ERR index at line {n + 1}")
        card = str(row.get("card_id"))
        if not card.isdigit():
            raise ErrError(f"an ERR card id that is not a number: {card!r}")
        if row.get("status") != 200:
            counts[f"err_index_rows_left_out_status_{row.get('status')}"] += 1
            continue
        if row.get("valid") is False:
            counts["err_index_rows_left_out_failed_fetch_check"] += 1
            continue
        if card in out:
            counts["err_index_rows_left_out_card_listed_again"] += 1
        out[card] = row
    return out


def card_versions(index: Mapping[str, Mapping[str, Any]], pages: Path,
                  counts: collections.Counter) -> Iterator[tuple[str, str, str, str, str, dict[str, Any]]]:
    """One version per listed page whose bytes match the index."""
    for card in sorted(index, key=int):
        row = index[card]
        path = pages / f"{card}.html"
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            counts["err_index_rows_left_out_page_not_on_disk"] += 1
            continue
        if hashlib.sha256(data).hexdigest() != row.get("sha256"):
            counts["err_index_rows_left_out_page_differs_from_index"] += 1
            continue
        fields = parse_card(data.decode("utf-8", errors="replace"))
        counts["err_card"] += 1
        counts["err_card_with_munich_no"] += 1 if fields.get("munich_no") else 0
        counts["err_card_with_no_field"] += 0 if set(fields) - {"image_credits"} else 1
        title = fields.get("title") or f"ERR card {card}"
        yield (f"err-card:{card}", "err-card-page", fetched(row.get("fetched_at")), str(title), "err_card", {
            "card_id": card, "url": row.get("url"), "page_sha256": row.get("sha256"),
            "found_by": row.get("source") or "wikidata", "fetched_at": row.get("fetched_at"), **fields,
            "terms": ERR_TERMS, "disclaimer": ERR_DISCLAIMER})


def album_versions(files: Iterable[tuple[str, Iterable[Mapping[str, Any]]]],
                   counts: collections.Counter) -> Iterator[tuple[str, str, str, str, str, dict[str, Any]]]:
    """One version per catalogue record. The RG 238 file wraps each record in ``record``. A record
    served twice, the same both times, is left out and counted; a record that differs is kept as
    its own version."""
    seen: dict[str, list[str]] = collections.defaultdict(list)
    for key, rows in files:
        stem = Path(key).name.removesuffix(".jsonl")
        for row in rows:
            counts["err_album_rows_read"] += 1
            record = row.get("record", row)
            na_id = str(record["naId"])
            body = json.dumps(record, sort_keys=True, ensure_ascii=False)
            family = f"{stem}:{na_id}"
            if body in seen[na_id]:
                counts["err_album_rows_left_out_same_record_again"] += 1
                continue
            if seen[na_id]:
                counts["err_album_rows_kept_same_id_differs"] += 1
                family = f"{family}:{hashlib.sha256(body.encode()).hexdigest()[:12]}"
            seen[na_id].append(body)
            counts["nara_err_album"] += 1
            objects = record.get("digitalObjects") or []
            yield (f"nara-err-album:{na_id}", family, ALBUMS_ISSUED, str(record.get("title") or na_id), "nara_err_album", {
                "na_id": na_id, "url": f"https://catalog.archives.gov/id/{na_id}", "source_file": key,
                "title": record.get("title"), "level": record.get("levelOfDescription"),
                "use_restriction": (record.get("useRestriction") or {}).get("status"),
                "access_restriction": (record.get("accessRestriction") or {}).get("status"),
                "digital_objects": len(objects), "record_verbatim": body, "terms": ALBUM_TERMS})


def build_err_network(cards: Iterable[Mapping[str, Any]], *, max_evidence: int = 5) -> dict[str, Any]:
    """Build a directed actor-collection-intake-transfer-repatriation network from parsed ERR cards.

    Returns ``{"nodes": [...], "edges": [...], "summary": {...}}``. Every edge carries the
    number of supporting cards and up to ``max_evidence`` card IDs.
    """
    node_meta: dict[str, dict[str, Any]] = {}
    edge_cards: dict[tuple[str, str, str], list[str]] = collections.defaultdict(list)
    total_cards = 0

    def touch(nid: str, kind: str, label: str) -> str:
        entry = node_meta.get(nid)
        if entry is None:
            node_meta[nid] = {"id": nid, "kind": kind, "label": label, "cards": 0, "in_degree": 0, "out_degree": 0}
        node_meta[nid]["cards"] += 1
        return nid

    def add_edge(src: str, dst: str, rel: str, card_id: str) -> None:
        if src == dst:
            return
        edge_cards[(src, dst, rel)].append(card_id)

    for card in cards:
        total_cards += 1
        cid = str(card.get("card_id") or card.get("inventory_number") or total_cards)
        seen_in_card: set[str] = set()

        def card_node(kind: str, raw: str) -> str:
            label = " ".join(str(raw).split()).strip()
            nid = f"{kind}:{label.lower()}"
            if nid not in seen_in_card:
                seen_in_card.add(nid)
                touch(nid, kind, label)
            return nid

        collections_raw = card.get("collections") or []
        if isinstance(collections_raw, str):
            collections_raw = json.loads(collections_raw)
        owners_raw = card.get("owners") or []
        if isinstance(owners_raw, str):
            owners_raw = json.loads(owners_raw)
        transfers_raw = card.get("transfers") or []
        if isinstance(transfers_raw, str):
            transfers_raw = json.loads(transfers_raw)
        repatriations_raw = card.get("repatriations") or []
        if isinstance(repatriations_raw, str):
            repatriations_raw = json.loads(repatriations_raw)

        col_nodes = [card_node("collection", c) for c in collections_raw if str(c).strip()]
        own_nodes = [card_node("owner", o) for o in owners_raw if str(o).strip()]
        for o in own_nodes:
            for c in col_nodes:
                add_edge(o, c, "part_of_collection", cid)

        chain_heads = col_nodes or own_nodes
        intake = str(card.get("intake_place") or "").strip()
        prev_stops: list[str] = []
        if intake:
            intake_id = card_node("intake", intake)
            for h in chain_heads:
                add_edge(h, intake_id, "intake", cid)
            prev_stops = [intake_id]
        else:
            prev_stops = list(chain_heads)

        for step in transfers_raw:
            place = str((step or {}).get("place") or "").strip()
            if not place:
                continue
            stop_id = card_node("transfer", place)
            for prev in prev_stops:
                add_edge(prev, stop_id, "transferred_to", cid)
            prev_stops = [stop_id]

        if card.get("munich_no"):
            ccp_id = card_node("depot", "Munich Central Collecting Point")
            for prev in prev_stops:
                add_edge(prev, ccp_id, "recorded_at_ccp", cid)
            prev_stops = [ccp_id]

        for rep in repatriations_raw:
            dest = str((rep or {}).get("to") or (rep or {}).get("value") or "").strip()
            if not dest or dest.lower() in ("yes", "no"):
                continue
            rep_id = card_node("repatriation", dest)
            for prev in prev_stops:
                add_edge(prev, rep_id, "repatriated_to", cid)

    edges: list[dict[str, Any]] = []
    for (src, dst, rel), cids in sorted(edge_cards.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        unique_cids = list(dict.fromkeys(cids))
        node_meta[src]["out_degree"] += 1
        node_meta[dst]["in_degree"] += 1
        edges.append({
            "source": src,
            "target": dst,
            "relation": rel,
            "weight": len(unique_cids),
            "sample_cards": unique_cids[:max_evidence],
        })

    nodes = sorted(node_meta.values(), key=lambda n: (-n["cards"], n["id"]))
    by_kind = collections.Counter(n["kind"] for n in nodes)
    return {
        "nodes": nodes,
        "edges": edges,
        "summary": {
            "cards": total_cards,
            "nodes": len(nodes),
            "edges": len(edges),
            "nodes_by_kind": dict(sorted(by_kind.items())),
        },
    }
