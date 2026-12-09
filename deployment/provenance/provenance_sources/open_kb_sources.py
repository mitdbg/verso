"""Akmon-native source adapters for Verso's open provenance datasets and reference corpora.

Every adapter follows Akmon's incremental-source contract (``ContentHashProbe``,
deterministic ``NodeFact`` / ``EdgeFact`` output conforming to
``deployment/provenance/schemas/verso_kb.yaml`` and ``schemas/bridges/verso_kb_links.yaml``)
and enforces Verso's privacy, licensing, and epistemic invariants:

- **KnoedlerSource** (Getty Knoedler Stock Books, CC0 1.0): strips ``Buy Auth Addr 1/2``.
- **BelgiumLootedSource** (lootedart.belgium.be, Belgian public information): metadata
  only (no images/PDFs), researcher-lead disclaimer, ERR & M-Aktion inventory codes.
- **AgorhaSource** (INHA AGORHA RAMA / Rothschild / Asian Art): strictly filtered to
  notices explicitly stating ``CC BY 4.0``; strips ``addressInformation`` and
  ``mediaInformation``; uses canonical ``computedFacetPerson`` names and documented
  ``personLinkInformation`` associates.
- **MkgHamburgSource** (MKG Hamburg LIDO XML, CC0 1.0): decorative arts, furniture,
  ceramics, and paintings with canonical museum holding stop.
- **ReferenceKbSource**: dated legal frameworks + passages (``legal_corpus.yaml``) and
  seed authority records (``authority_seed.yaml``).
"""
from __future__ import annotations

import csv
import dataclasses
import glob
import hashlib
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterator, Mapping

import yaml

from okg.substrate.library.sources.base import EdgeFact, NodeFact, SourceRun
from okg.substrate.library.sources.content_hash_probe import ContentHashProbe

_ERR_CODE_RE = re.compile(
    r"\b((?:MA-[A-Z]{1,4}|ERR|R|Ka|Sel|DW|B|G|H|M|P|S|W)\s*[-.]?\s*\d{1,5}(?:[a-zA-Z]|/\d+)?)\b"
)
_MUNICH_CODE_RE = re.compile(
    r"\b(?:M[üu]n(?:ich|chen)?\s*(?:CCP\s*)?(?:Nr\.?|No\.?)?|M[üu]\.?\s*Nr\.?)\s*[:#]?\s*(\d{1,5}(?:[a-zA-Z]|/\d+)?)\b",
    re.I,
)
_YEAR_RE = re.compile(r"\b(1[4-9]\d{2}|20[0-2]\d)\b")


def _strip_html(raw: str) -> str:
    txt = re.sub(r"(?i)<br\s*/?>", "\n", raw or "")
    txt = html.unescape(re.sub(r"(?s)<[^>]+>", " ", txt)).replace("\xa0", " ")
    return re.sub(r"[ \t\r\n]+", " ", txt).strip()


def _norm_err(raw: str) -> str:
    return re.sub(r"\s+", "", raw).upper().strip(".-")


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _record_to_node_fact(rec: Mapping[str, Any], *, rev: str) -> NodeFact:
    rid = str(rec["id"])
    src = rec.get("source") if isinstance(rec.get("source"), Mapping) else {}
    return NodeFact(
        node_id=f"provrec:{rid}",
        subtype="provenance_record",
        attrs={
            "record_id": rid,
            "kind": str(rec.get("kind") or ""),
            "kind_label": str(rec.get("kind_label") or ""),
            "title": str(rec.get("title") or rid)[:500],
            "artist": str(rec.get("artist") or "")[:300],
            "source_name": str(src.get("name") or "")[:300],
            "source_ref": str(src.get("ref") or "")[:300],
            "source_url": str(src.get("url") or "")[:500],
            "licence": str(src.get("licence") or "")[:300],
            "has_image": "true" if rec.get("has_image") else "false",
            "picture_file": str(rec.get("picture_file") or ""),
            "body_json": json.dumps(rec.get("body") or {}, ensure_ascii=False),
            "numbers_json": json.dumps(rec.get("numbers") or [], ensure_ascii=False),
        },
        source_record_id={"record_id": rid},
        source_revision={"content_hash": rev},
    )


def parse_knoedler_row(row: Mapping[str, str]) -> dict[str, Any] | None:
    """Parse one Getty Knoedler CSV row; strips ``Buy Auth Addr 1/2``."""
    pi_no = (row.get("PI Record No.") or row.get("\ufeffPI Record No.") or "").strip()
    if not pi_no:
        return None
    rid = f"knoedler:{pi_no}"
    title = (row.get("Title") or "").strip() or f"Knoedler stock entry {pi_no}"
    artist = (row.get("Artist Name 1") or row.get("Art. Authority 1") or "").strip()
    stock_book = (row.get("Stock Book No.") or "").strip()
    kn_num = (row.get("Knoedler Number") or "").strip()
    entry_y = (row.get("Entry Date-Year") or "").strip()
    sale_y = (row.get("Sale Date-Year") or "").strip()
    entry_date = "-".join(p for p in (entry_y, (row.get("Entry Date-Month") or "").strip(), (row.get("Entry Date-Day") or "").strip()) if p)
    sale_date = "-".join(p for p in (sale_y, (row.get("Sale Date-Month") or "").strip(), (row.get("Sale Date-Day") or "").strip()) if p)

    fields: list[dict[str, str]] = [{"label": "PI Record No.", "value": pi_no}]
    for col, lbl in (
        ("Stock Book No.", "Stock book"),
        ("Knoedler Number", "Knoedler number"),
        ("Genre", "Genre"),
        ("Subject", "Subject"),
        ("Materials", "Materials"),
        ("Dimensions", "Dimensions"),
        ("Description", "Description"),
        ("Seller Name 1", "Seller"),
        ("Seller Name 2", "Seller"),
        ("Buyer Name 1", "Buyer"),
        ("Buyer Name 2", "Buyer"),
        ("Prev. Owner", "Previous owner"),
        ("Post Owner", "Post owner"),
        ("Present Loc Inst", "Present institution"),
        ("Present Loc Geog", "Present location"),
        ("Present Loc Acc", "Present accession"),
        ("Transaction", "Transaction"),
        ("Knoedler Share", "Knoedler share"),
    ):
        val = (row.get(col) or "").strip()
        if val:
            fields.append({"label": lbl, "value": val})
    if entry_date:
        fields.append({"label": "Entry date", "value": entry_date})
    if sale_date:
        fields.append({"label": "Sale date", "value": sale_date})
    if (row.get("Price Amount") or "").strip():
        cur = (row.get("Price Currency") or "").strip()
        fields.append({"label": "Sale price", "value": f"{cur} {row['Price Amount'].strip()}".strip()})

    numbers: list[dict[str, str]] = []
    if kn_num:
        numbers.append({"kind": "knoedler", "norm": kn_num.lower(), "verbatim": f"Knoedler {kn_num}", "how": "stated"})

    source = {
        "name": "Getty Provenance Index, M. Knoedler & Co. Stock Books (1872–1970)",
        "ref": f"PI {pi_no}" + (f" (Book {stock_book}, No. {kn_num})" if kn_num else ""),
        "url": f"https://piprod.getty.edu/starweb/pi/servlet.starweb?path=pi/pi.web&search=pi_record_no={pi_no}",
        "licence": "CC0 1.0 Universal (Getty Research Institute)",
        "credit": "Data from the Getty Provenance Index, M. Knoedler & Co. Stock Books, Getty Research Institute, CC0 1.0. Modified: buyer street addresses stripped.",
    }
    body = {
        "id": rid,
        "kind": "knoedler",
        "kind_label": "Knoedler stock book entry",
        "kind_note": "M. Knoedler & Co. dealer stock book entry (CC0 1.0, Getty Research Institute). Buyer street addresses are omitted.",
        "title": title,
        "artist": artist,
        "source": source,
        "fields": fields,
        "numbers": numbers,
        "compare": {
            "title": [title],
            **({"artist": [artist]} if artist else {}),
            **({"size": [row["Dimensions"].strip()]} if row.get("Dimensions") else {}),
        },
        "images": [],
        "reading": [],
    }
    return {"id": rid, "kind": "knoedler", "kind_label": "Knoedler stock book entry", "title": title, "artist": artist, "source": source, "body": body, "numbers": numbers}


def parse_belgium_html(page_html: str, *, node_id: str) -> dict[str, Any] | None:
    """Parse one Belgian Looted Art HTML page (metadata only, zero images/PDFs)."""
    canon_m = re.search(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', page_html, re.I)
    meta_desc_m = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]+)"', page_html, re.I)
    main_m = re.search(r"<main[^>]*>(.*?)</main>", page_html, re.S | re.I)
    body_html = main_m.group(1) if main_m else page_html

    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", body_html, re.S | re.I)
    h1_text = _strip_html(h1_m.group(1)) if h1_m else ""
    url = html.unescape(canon_m.group(1)).strip() if canon_m else f"https://lootedart.belgium.be/en/node/{node_id}"
    meta_desc = html.unescape(meta_desc_m.group(1)).strip() if meta_desc_m else ""

    fields: list[dict[str, str]] = []
    fmap: dict[str, str] = {}
    for raw_lbl, raw_val in re.findall(
        r'class="[^"]*field__label[^"]*"[^>]*>(.*?)</div>\s*<div[^>]*class="[^"]*field__item[^"]*"[^>]*>(.*?)</div>',
        body_html,
        re.S | re.I,
    ):
        lbl = _strip_html(raw_lbl).rstrip(":").strip()
        val = _strip_html(raw_val)
        if not lbl or not val:
            continue
        fields.append({"label": lbl, "value": val})
        fmap.setdefault(lbl.lower(), val)

    if meta_desc:
        fields.insert(0, {"label": "Inventory / ERR reference", "value": meta_desc})

    title = fmap.get("art title") or h1_text or f"Belgian looted art record {node_id}"
    artist = fmap.get("artist") or ""
    if " - " in title and artist and title.startswith(artist):
        title = title.split(" - ", 1)[1].strip() or title

    rid = f"belgium:{node_id}"
    numbers: list[dict[str, str]] = []
    seen_nums: set[tuple[str, str]] = set()
    ref_hay = " ".join([meta_desc, " ".join(f["value"] for f in fields)])
    for m in _ERR_CODE_RE.finditer(ref_hay):
        norm = _norm_err(m.group(1))
        if len(norm) >= 3 and ("err", norm) not in seen_nums:
            seen_nums.add(("err", norm))
            numbers.append({"kind": "err", "norm": norm, "verbatim": m.group(1).strip(), "how": "stated"})
    for m in _MUNICH_CODE_RE.finditer(ref_hay):
        norm = m.group(1).lstrip("0") or m.group(1)
        if ("munich", norm) not in seen_nums:
            seen_nums.add(("munich", norm))
            numbers.append({"kind": "munich", "norm": norm, "verbatim": m.group(0).strip(), "how": "stated"})

    source = {
        "name": "Belgian Looted Art Database (FPS Economy / ORE)",
        "ref": meta_desc or f"node/{node_id}",
        "url": url,
        "licence": "Belgian public information (unconditional reuse of text/metadata; images & PDFs excluded)",
    }
    body = {
        "id": rid,
        "kind": "belgium_looted",
        "kind_label": "Belgian looted art report",
        "kind_note": "Reported wartime loss / ERR recovery listing from lootedart.belgium.be for researcher verification — never an automated determination of current ownership.",
        "title": title,
        "artist": artist,
        "source": source,
        "fields": fields,
        "numbers": numbers,
        "compare": {"title": [title], **({"artist": [artist]} if artist else {})},
        "images": [],
        "reading": [],
    }
    return {"id": rid, "kind": "belgium_looted", "kind_label": "Belgian looted art report", "title": title, "artist": artist, "source": source, "body": body, "numbers": numbers}


def _agorha_is_cc_by_4(content: Mapping[str, Any]) -> bool:
    mgmt = content.get("recordManagementInformation")
    if not isinstance(mgmt, Mapping):
        return False
    blob = json.dumps(mgmt, ensure_ascii=False)
    return "CC BY 4.0" in blob or "Attribution 4.0" in blob


def parse_agorha_record(rec: Mapping[str, Any], *, folder: str) -> dict[str, Any] | None:
    """Parse one INHA AGORHA notice iff it explicitly states CC BY 4.0; strips addresses & media."""
    content = rec.get("content")
    internal = rec.get("internal")
    if not isinstance(content, Mapping) or not isinstance(internal, Mapping):
        return None
    if not _agorha_is_cc_by_4(content):
        return None

    uid = str(internal.get("uniqueKey") or rec.get("id") or "").strip()
    if not uid:
        return None
    permalink = str(internal.get("permalink") or "").strip() or None

    kind_map = {
        "db76_PERSON": ("agorha_rama", "INHA AGORHA Occupied-Paris art market (RAMA)"),
        "db68_ARTWORK": ("agorha_rothschild", "INHA AGORHA Rothschild collection"),
        "db81_PERSON": ("agorha_asian_art", "INHA AGORHA Asian art collectors in France"),
        "db81_COLLECTION": ("agorha_asian_art", "INHA AGORHA Asian art collectors in France"),
    }
    kind, kind_label = kind_map.get(folder, ("agorha_rothschild", "INHA AGORHA record"))
    rid = f"agorha:{folder.lower()}:{uid}"

    ident = content.get("identificationInformation") if isinstance(content.get("identificationInformation"), Mapping) else {}
    fields: list[dict[str, str]] = []
    title = ""
    artist = ""

    cfp = content.get("computedFacetPerson")
    if isinstance(cfp, list) and cfp and isinstance(cfp[0], str):
        cand = cfp[0].rsplit("/", 1)[-1].strip()
        if cand:
            title = _strip_html(cand)
    if not title:
        names = ident.get("name")
        if isinstance(names, list) and names:
            n0 = names[0] if isinstance(names[0], Mapping) else {}
            fn = (n0.get("firstname") or n0.get("firstName") or {}).get("value", "") if isinstance(n0.get("firstname") or n0.get("firstName"), Mapping) else ""
            ln = (n0.get("lastname") or n0.get("lastName") or n0.get("name") or {}).get("value", "") if isinstance(n0.get("lastname") or n0.get("lastName") or n0.get("name"), Mapping) else ""
            full = (n0.get("fullname") or n0.get("fullName") or {}).get("value", "") if isinstance(n0.get("fullname") or n0.get("fullName"), Mapping) else ""
            title = _strip_html(full or f"{fn} {ln}".strip())

    pl_info = content.get("personLinkInformation")
    if isinstance(pl_info, Mapping):
        plinks = pl_info.get("personLink")
        if isinstance(plinks, list):
            for pl in plinks[:12]:
                if not isinstance(pl, Mapping):
                    continue
                p_obj = pl.get("person")
                if not isinstance(p_obj, Mapping):
                    continue
                p_path = str(p_obj.get("conceptPath") or "").rsplit("/", 1)[-1].strip()
                p_val = p_path or _strip_html(str(p_obj.get("value") or "")).split("(", 1)[0].strip()
                if p_val and len(p_val) >= 2:
                    fields.append({"label": "Documented associate", "value": p_val[:180]})

    if not title:
        for key in ("identification", "title", "designation"):
            val = ident.get(key)
            if isinstance(val, list) and val:
                v0 = val[0]
                if isinstance(v0, Mapping):
                    t_obj = v0.get("title") or v0.get("value") or v0.get("label")
                    if isinstance(t_obj, Mapping) and t_obj.get("value"):
                        title = _strip_html(str(t_obj["value"]))
                        break
                    if isinstance(t_obj, str) and t_obj.strip():
                        title = _strip_html(t_obj)
                        break
    if not title:
        title = _strip_html(str(internal.get("digest") or f"AGORHA {folder} {uid}"))[:200]

    for section_key, label in (
        ("identificationInformation", "Note"),
        ("activityInformation", "Activity"),
        ("historicalInformation", "History"),
        ("descriptionInformation", "Description"),
    ):
        sec = content.get(section_key)
        if not isinstance(sec, Mapping):
            continue
        notes = sec.get("note")
        if isinstance(notes, list):
            for n in notes[:3]:
                if isinstance(n, Mapping):
                    for nv in n.values():
                        if isinstance(nv, Mapping) and isinstance(nv.get("value"), str):
                            clean = _strip_html(nv["value"])
                            if clean and len(clean) >= 4:
                                fields.append({"label": label, "value": clean[:1500]})
                                break

    creation = content.get("creationInformation")
    if isinstance(creation, Mapping):
        creators = creation.get("creator")
        if isinstance(creators, list) and creators and isinstance(creators[0], Mapping):
            c_lbl = creators[0].get("person") or creators[0].get("label")
            if isinstance(c_lbl, Mapping) and c_lbl.get("value"):
                artist = _strip_html(str(c_lbl["value"]))

    ref_info = content.get("referenceInformation")
    if isinstance(ref_info, Mapping):
        refs = ref_info.get("reference")
        if isinstance(refs, list):
            for r_item in refs[:4]:
                if isinstance(r_item, Mapping):
                    rv = r_item.get("value") or r_item.get("label")
                    if isinstance(rv, Mapping) and rv.get("value"):
                        txt = _strip_html(str(rv["value"]))
                        if txt:
                            fields.append({"label": "Reference", "value": txt[:300]})

    source = {
        "name": "Institut national d'histoire de l'art (France), AGORHA",
        "ref": str(uid),
        "url": permalink,
        "licence": "Attribution 4.0 International (CC BY 4.0) — text/metadata only; illustrations excluded",
        "credit": "Institut national d'histoire de l'art (France), AGORHA",
    }
    body: dict[str, Any] = {
        "id": rid,
        "kind": kind,
        "kind_label": kind_label,
        "title": title,
        "artist": artist,
        "source": source,
        "fields": fields,
        "numbers": [],
        "compare": {"title": [title], **({"artist": [artist]} if artist else {})},
        "images": [],
        "reading": [],
    }
    if kind == "agorha_rama":
        body["kind_note"] = "INHA RAMA biographical notice of a person or firm active in the French art market (1940–1945) — a scholarly reference, never an accusation."
    return {"id": rid, "kind": kind, "kind_label": kind_label, "title": title, "artist": artist, "source": source, "body": body, "numbers": []}


# ---- Incremental Akmon Source Adapters ----

class KnoedlerSource:
    """Akmon adapter for Getty M. Knoedler & Co. Stock Books (CC0 1.0)."""

    name = "system:verso_knoedler"
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, raw_root: Any) -> None:
        self.deployment = deployment
        self.csv_path = Path(str(raw_root)) / "getty_knoedler" / "knoedler.csv"
        self.change_probe = ContentHashProbe(
            content_items=self._files,
            config={"name": self.name, "csv": str(self.csv_path)},
            emit_targets=[sys.modules[__name__]],
        )

    def _files(self) -> list[tuple[str, Path]]:
        return [("knoedler.csv", self.csv_path)] if self.csv_path.is_file() else []

    def run(self, run_id: Any, *, mode: str = "cursor", **_: Any) -> SourceRun:
        if not self.csv_path.is_file():
            return SourceRun(facts=[], completed_scope=True, next_cursor={}, run_mode=mode)
        rev = _file_sha(self.csv_path)

        def _stream() -> Iterator[NodeFact]:
            with self.csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
                for row in csv.DictReader(fh):
                    rec = parse_knoedler_row(row)
                    if rec is not None:
                        yield _record_to_node_fact(rec, rev=rev)

        return dataclasses.replace(
            SourceRun(facts=_stream(), completed_scope=True, next_cursor={}, run_mode=mode),
            applied_raw_token=self.change_probe.token_from_item_hashes({"knoedler.csv": rev}),
            applied_token_scope="global",
            applied_token_authority="exact",
        )


class BelgiumLootedSource:
    """Akmon adapter for Belgian Looted Art Database (metadata only)."""

    name = "system:verso_belgium_looted"
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, raw_root: Any) -> None:
        self.deployment = deployment
        self.work_dir = Path(str(raw_root)) / "belgium_lootedart" / "work"
        self.change_probe = ContentHashProbe(
            content_items=self._files,
            config={"name": self.name, "work_dir": str(self.work_dir)},
            emit_targets=[sys.modules[__name__]],
        )

    def _files(self) -> list[tuple[str, Path]]:
        if not self.work_dir.is_dir():
            return []
        return [(p.name, p) for p in sorted(self.work_dir.glob("*.html"))]

    def run(self, run_id: Any, *, mode: str = "cursor", **_: Any) -> SourceRun:
        files = self._files()
        if not files:
            return SourceRun(facts=[], completed_scope=True, next_cursor={}, run_mode=mode)
        hashes = {k: _file_sha(p) for k, p in files}

        def _stream() -> Iterator[NodeFact]:
            for name, path in files:
                rec = parse_belgium_html(path.read_text(encoding="utf-8", errors="replace"), node_id=path.stem)
                if rec is not None:
                    yield _record_to_node_fact(rec, rev=hashes[name])

        return dataclasses.replace(
            SourceRun(facts=_stream(), completed_scope=True, next_cursor={}, run_mode=mode),
            applied_raw_token=self.change_probe.token_from_item_hashes(hashes),
            applied_token_scope="global",
            applied_token_authority="exact",
        )


class AgorhaSource:
    """Akmon adapter for INHA AGORHA (strict CC BY 4.0 filter)."""

    name = "system:verso_agorha"
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, raw_root: Any) -> None:
        self.deployment = deployment
        self.exports_dir = Path(str(raw_root)) / "agorha_market" / "exports"
        self.change_probe = ContentHashProbe(
            content_items=self._files,
            config={"name": self.name, "exports_dir": str(self.exports_dir)},
            emit_targets=[sys.modules[__name__]],
        )

    def _files(self) -> list[tuple[str, Path]]:
        out: list[tuple[str, Path]] = []
        for folder in ("db76_PERSON", "db68_ARTWORK", "db81_PERSON", "db81_COLLECTION"):
            for fpath in sorted(glob.glob(str(self.exports_dir / folder / "p*.json"))):
                p = Path(fpath)
                out.append((f"{folder}/{p.name}", p))
        return out

    def run(self, run_id: Any, *, mode: str = "cursor", **_: Any) -> SourceRun:
        files = self._files()
        if not files:
            return SourceRun(facts=[], completed_scope=True, next_cursor={}, run_mode=mode)
        hashes = {k: _file_sha(p) for k, p in files}

        def _stream() -> Iterator[NodeFact]:
            for key, path in files:
                folder = key.split("/", 1)[0]
                data = json.loads(path.read_text(encoding="utf-8"))
                items = data if isinstance(data, list) else []
                if isinstance(data, dict):
                    for v in data.values():
                        if isinstance(v, list) and v and isinstance(v[0], dict):
                            items = v
                            break
                for raw in items:
                    rec = parse_agorha_record(raw, folder=folder)
                    if rec is not None:
                        yield _record_to_node_fact(rec, rev=hashes[key])

        return dataclasses.replace(
            SourceRun(facts=_stream(), completed_scope=True, next_cursor={}, run_mode=mode),
            applied_raw_token=self.change_probe.token_from_item_hashes(hashes),
            applied_token_scope="global",
            applied_token_authority="exact",
        )


class MkgHamburgSource:
    """Akmon adapter for Museum für Kunst und Gewerbe Hamburg LIDO XML (CC0 1.0)."""

    name = "system:verso_mkg_hamburg"
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, raw_root: Any) -> None:
        self.deployment = deployment
        self.mkg_dir = Path(str(raw_root)) / "mkg_hamburg"
        self.change_probe = ContentHashProbe(
            content_items=self._files,
            config={"name": self.name, "mkg_dir": str(self.mkg_dir)},
            emit_targets=[sys.modules[__name__]],
        )

    def _files(self) -> list[tuple[str, Path]]:
        if not self.mkg_dir.is_dir():
            return []
        return [(p.name, p) for p in sorted(self.mkg_dir.glob("mkg_lido*.xml"))]

    def run(self, run_id: Any, *, mode: str = "cursor", **_: Any) -> SourceRun:
        files = self._files()
        if not files:
            return SourceRun(facts=[], completed_scope=True, next_cursor={}, run_mode=mode)
        hashes = {k: _file_sha(p) for k, p in files}

        def _stream() -> Iterator[NodeFact]:
            for key, xml_path in files:
                rev = hashes[key]
                for _ev, elem in ET.iterparse(str(xml_path), events=("end",)):
                    if not elem.tag.endswith("}lido") and elem.tag != "lido":
                        continue
                    rec_id = title = artist = obj_type = date_str = meas = credit = inv_no = ""
                    for child in elem.iter():
                        tag = child.tag.split("}")[-1]
                        txt = (child.text or "").strip()
                        if not txt:
                            continue
                        if tag == "lidoRecID" and not rec_id:
                            rec_id = txt
                        elif tag == "appellationValue" and not title:
                            title = txt
                        elif tag == "nameActorSet" and not artist:
                            artist = txt
                        elif tag == "term" and not obj_type and len(txt) < 80:
                            obj_type = txt
                        elif tag == "displayDate" and not date_str:
                            date_str = txt
                        elif tag == "displayObjectMeasurements" and not meas:
                            meas = txt
                        elif tag == "workID" and not inv_no:
                            inv_no = txt
                        elif tag == "creditLine" and not credit:
                            credit = txt
                    elem.clear()
                    if not rec_id:
                        continue
                    rid = f"mkg:{rec_id.split('/')[-1]}"
                    fields = [{"label": "Institution", "value": "Museum für Kunst und Gewerbe Hamburg"}]
                    for lbl, val in (
                        ("Object type", obj_type),
                        ("Date", date_str),
                        ("Measurements", meas),
                        ("Inventory number", inv_no),
                        ("Credit line", credit),
                    ):
                        if val:
                            fields.append({"label": lbl, "value": val})
                    source = {
                        "name": "Museum für Kunst und Gewerbe Hamburg",
                        "ref": inv_no or rec_id,
                        "url": f"https://sammlungonline.mkg-hamburg.de/de/object/{rec_id.split('/')[-1]}",
                        "licence": "CC0 1.0 Universal (MKG Hamburg Open Data)",
                    }
                    body = {
                        "id": rid,
                        "kind": "mkg_hamburg",
                        "kind_label": "Museum für Kunst und Gewerbe Hamburg object",
                        "title": title or f"MKG Hamburg {inv_no or rec_id}",
                        "artist": artist,
                        "source": source,
                        "fields": fields,
                        "numbers": [],
                        "compare": {"title": [title or rid], **({"artist": [artist]} if artist else {}), **({"size": [meas]} if meas else {})},
                        "images": [],
                        "reading": [],
                    }
                    yield _record_to_node_fact(
                        {"id": rid, "kind": "mkg_hamburg", "kind_label": body["kind_label"], "title": body["title"], "artist": artist, "source": source, "body": body, "numbers": []},
                        rev=rev,
                    )

        return dataclasses.replace(
            SourceRun(facts=_stream(), completed_scope=True, next_cursor={}, run_mode=mode),
            applied_raw_token=self.change_probe.token_from_item_hashes(hashes),
            applied_token_scope="global",
            applied_token_authority="exact",
        )


class ReferenceKbSource:
    """Akmon adapter for authority_seed.yaml and legal_corpus.yaml."""

    name = "system:verso_reference_kb"
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, reference_dir: Any) -> None:
        self.deployment = deployment
        self.ref_dir = Path(str(reference_dir))
        self.change_probe = ContentHashProbe(
            content_items=self._files,
            config={"name": self.name, "ref_dir": str(self.ref_dir)},
            emit_targets=[sys.modules[__name__]],
        )

    def _files(self) -> list[tuple[str, Path]]:
        out: list[tuple[str, Path]] = []
        for fn in ("authority_seed.yaml", "legal_corpus.yaml"):
            p = self.ref_dir / fn
            if p.is_file():
                out.append((fn, p))
        return out

    def run(self, run_id: Any, *, mode: str = "cursor", **_: Any) -> SourceRun:
        files = self._files()
        hashes = {k: _file_sha(p) for k, p in files}
        facts: list[NodeFact | EdgeFact] = []

        auth_path = self.ref_dir / "authority_seed.yaml"
        if auth_path.is_file():
            data = yaml.safe_load(auth_path.read_text(encoding="utf-8")) or {}
            rev = hashes["authority_seed.yaml"]
            for item in data.get("authorities") or []:
                scheme = str(item["scheme"])
                ext_id = str(item["external_id"])
                nid = f"authority:{scheme}:{ext_id}"
                facts.append(
                    NodeFact(
                        node_id=nid,
                        subtype="authority_entity",
                        attrs={
                            "scheme": scheme,
                            "external_id": ext_id,
                            "entity_class": str(item.get("entity_class") or "concept"),
                            "preferred_label": str(item.get("preferred_label") or ext_id),
                            "canonical_uri": str(item.get("canonical_uri") or ""),
                            "release_id": str(item.get("release_id") or "seed"),
                            "source_uri": str(item.get("source_uri") or item.get("canonical_uri") or ""),
                            "rights": str(item.get("rights") or ""),
                            "alt_labels_json": json.dumps(item.get("alt_labels") or [], ensure_ascii=False),
                        },
                        source_record_id={"authority": f"{scheme}:{ext_id}"},
                        source_revision={"content_hash": rev},
                    )
                )

        legal_path = self.ref_dir / "legal_corpus.yaml"
        if legal_path.is_file():
            data = yaml.safe_load(legal_path.read_text(encoding="utf-8")) or {}
            rev = hashes["legal_corpus.yaml"]
            for doc in data.get("documents") or []:
                doc_id = str(doc["id"])
                fnid = f"legal_framework:{doc_id}"
                facts.append(
                    NodeFact(
                        node_id=fnid,
                        subtype="legal_framework",
                        attrs={
                            "doc_id": doc_id,
                            "title": str(doc["title"]),
                            "jurisdiction": str(doc.get("jurisdiction") or ""),
                            "effective_from": str(doc.get("effective_from") or ""),
                            "effective_to": str(doc.get("effective_to") or ""),
                            "citation": str(doc.get("citation") or ""),
                            "summary": str(doc.get("summary") or ""),
                            "source_url": str(doc.get("source_url") or ""),
                            "rights": str(doc.get("rights") or ""),
                            "status": str(doc.get("status") or "historical"),
                        },
                        source_record_id={"legal_doc": doc_id},
                        source_revision={"content_hash": rev},
                    )
                )
                for idx_p, p in enumerate(doc.get("passages") or []):
                    pid = str(p.get("id") or f"{doc_id}#{p.get('anchor') or idx_p}")
                    pnid = f"legal_passage:{pid}"
                    sec_ref = str(p.get("section_ref") or p.get("section_label") or p.get("anchor") or "")
                    excerpt = str(p.get("excerpt") or p.get("text") or "")
                    facts.append(
                        NodeFact(
                            node_id=pnid,
                            subtype="legal_passage",
                            attrs={
                                "passage_id": pid,
                                "doc_id": doc_id,
                                "section_ref": sec_ref,
                                "heading": str(p.get("heading") or ""),
                                "excerpt": excerpt,
                                "language": str(p.get("language") or "en"),
                                "effective_from": str(p.get("effective_from") or doc.get("effective_from") or ""),
                                "effective_to": str(p.get("effective_to") or doc.get("effective_to") or ""),
                            },
                            source_record_id={"legal_passage": pid},
                            source_revision={"content_hash": rev},
                        )
                    )
                    facts.append(
                        EdgeFact(
                            src=pnid,
                            dst=fnid,
                            edge_type="passage_of_framework",
                            attrs={"section_ref": sec_ref},
                            source_record_id={"legal_passage": pid},
                            source_revision={"content_hash": rev},
                        )
                    )

        return dataclasses.replace(
            SourceRun(facts=facts, completed_scope=True, next_cursor={}, run_mode=mode),
            applied_raw_token=self.change_probe.token_from_item_hashes(hashes),
            applied_token_scope="global",
            applied_token_authority="exact",
        )
