"""Akmon-native incremental source adapters for staged open-licensed museum & archive dumps.

Every adapter follows Akmon's incremental-source contract (``ContentHashProbe``,
canonical ``snake_case`` subtypes conforming to ``deployment/provenance/schemas/verso_kb.yaml``
and ``schemas/bridges/verso_kb_links.yaml``) and strictly obeys each dataset's rights audit:

- **MetOpenAccessSource** (CC0 1.0): extracts unique Getty ULAN artist authorities
  (``AuthorityEntity``) and paintings/drawings/sculptures with Wikidata QIDs.
- **ClevelandOpenAccessSource** (CC0 1.0): extracts artworks carrying structured
  ``provenance`` history arrays + holding stop (``cleveland-museum``).
- **AicOpenAccessSource** (CC0 1.0 — strips CC BY 4.0 ``description``): extracts
  artworks carrying non-empty ``provenance_text`` + holding stop (``aic-chicago``).
- **SmkPublicDomainSource** (strictly filtered ``public_domain == True``): extracts
  SMK Copenhagen works with non-empty ``object_history_note`` + holding stop (``smk-copenhagen``).
- **RkdCollectorsSource** (ODC-By 1.0, explicit ``RKD`` credit & deep link): extracts
  historical European collectors from ``collectors.nt.gz``.
"""
from __future__ import annotations

import csv
import dataclasses
import gzip
import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path
from typing import Any, Iterator, Mapping

from okg.substrate.library.sources.base import EdgeFact, NodeFact, SourceRun
from okg.substrate.library.sources.content_hash_probe import ContentHashProbe

_QID_RE = re.compile(r"\b(Q\d+)\b")
_ULAN_RE = re.compile(r"/ulan/(\d{6,10})\b")
_NT_LIT_RE = re.compile(r'^<([^>]+)>\s+<([^>]+)>\s+"((?:\\.|[^"\\])*)"')
_NT_URI_RE = re.compile(r"^<([^>]+)>\s+<([^>]+)>\s+<([^>]+)>")

OPEN_MUSEUM_PLACES: dict[str, dict[str, Any]] = {
    "met": {"id": "met-nyc", "name": "Metropolitan Museum of Art, New York", "kind": "museum", "country": "US", "lat": 40.7794, "lon": -73.9632, "qid": "Q160236"},
    "cleveland": {"id": "cleveland-museum", "name": "Cleveland Museum of Art", "kind": "museum", "country": "US", "lat": 41.5090, "lon": -81.6117, "qid": "Q657415"},
    "aic": {"id": "aic-chicago", "name": "Art Institute of Chicago", "kind": "museum", "country": "US", "lat": 41.8796, "lon": -87.6237, "qid": "Q239303"},
    "smk": {"id": "smk-copenhagen", "name": "Statens Museum for Kunst, Copenhagen", "kind": "museum", "country": "DK", "lat": 55.6887, "lon": 12.5784, "qid": "Q671384"},
}


def _file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _place_fact(key: str, *, rev: str) -> NodeFact:
    p = OPEN_MUSEUM_PLACES[key]
    return NodeFact(
        node_id=f"provplace:{p['id']}",
        subtype="provenance_place",
        attrs={
            "place_id": p["id"],
            "name": p["name"],
            "place_kind": p["kind"],
            "country": p["country"],
            "lat": str(p["lat"]),
            "lon": str(p["lon"]),
            "qid": p["qid"],
            "note": "",
        },
        source_record_id={"place_id": p["id"]},
        source_revision={"content_hash": rev},
    )


def _record_node_fact(
    *,
    rid: str,
    kind: str,
    kind_label: str,
    title: str,
    artist: str,
    source: Mapping[str, Any],
    fields: list[dict[str, str]],
    numbers: list[dict[str, str]],
    rev: str,
    size: str = "",
    images: list[dict[str, str]] | None = None,
) -> NodeFact:
    img_list = [dict(im) for im in (images or []) if isinstance(im, Mapping) and (im.get("url") or im.get("file"))]
    body: dict[str, Any] = {
        "id": rid,
        "kind": kind,
        "kind_label": kind_label,
        "title": title,
        "artist": artist,
        "source": dict(source),
        "fields": fields,
        "numbers": numbers,
        "compare": {
            "title": [title],
            **({"artist": [artist]} if artist else {}),
            **({"size": [size]} if size else {}),
        },
        "images": img_list,
        "reading": [],
    }
    return NodeFact(
        node_id=f"provrec:{rid}",
        subtype="provenance_record",
        attrs={
            "record_id": rid,
            "kind": kind,
            "kind_label": kind_label,
            "title": title[:500],
            "artist": artist[:300],
            "source_name": str(source.get("name") or "")[:300],
            "source_ref": str(source.get("ref") or "")[:300],
            "source_url": str(source.get("url") or "")[:500],
            "licence": str(source.get("licence") or "")[:300],
            "has_image": "true" if img_list else "false",
            "picture_file": "",
            "body_json": json.dumps(body, ensure_ascii=False),
            "numbers_json": json.dumps(numbers, ensure_ascii=False),
        },
        source_record_id={"record_id": rid},
        source_revision={"content_hash": rev},
    )


def parse_met_row(row: Mapping[str, str]) -> tuple[dict[str, Any] | None, list[tuple[str, str]]]:
    """Parse one Met Open Access CSV row. Returns (record_dict_or_None, [(ulan_id, artist_name), ...])."""
    ulans: list[tuple[str, str]] = []
    raw_ulan = (row.get("Artist ULAN URL") or "").strip()
    raw_artists = (row.get("Artist Display Name") or "").strip()
    if raw_ulan and raw_artists:
        u_parts = [p.strip() for p in raw_ulan.split("|")]
        a_parts = [p.strip() for p in raw_artists.split("|")]
        for idx, up in enumerate(u_parts):
            m = _ULAN_RE.search(up)
            if m:
                aname = a_parts[idx] if idx < len(a_parts) else a_parts[0]
                if aname and len(aname) >= 2:
                    ulans.append((m.group(1), aname))

    obj_id = (row.get("Object ID") or "").strip()
    wd_url = (row.get("Object Wikidata URL") or "").strip()
    qid_m = _QID_RE.search(wd_url)
    cls_low = ((row.get("Classification") or "") + " " + (row.get("Object Name") or "")).lower()
    is_target = bool(qid_m) and any(k in cls_low for k in ("paint", "drawing", "sculpt", "pastel", "watercolor", "panel", "canvas", "tapestry"))
    if not obj_id or not is_target:
        return None, ulans

    rid = f"met_open:{obj_id}"
    title = (row.get("Title") or "").strip() or f"Met object {obj_id}"
    artist = raw_artists.replace("|", "; ")
    acc_no = (row.get("Object Number") or "").strip()
    dims = (row.get("Dimensions") or "").strip()
    fields: list[dict[str, str]] = [{"label": "Institution", "value": "Metropolitan Museum of Art, New York"}]
    for col, lbl in (
        ("Object Number", "Accession number"),
        ("AccessionYear", "Accession year"),
        ("Object Date", "Date"),
        ("Medium", "Medium"),
        ("Dimensions", "Dimensions"),
        ("Classification", "Classification"),
        ("Credit Line", "Credit line"),
    ):
        v = (row.get(col) or "").strip()
        if v:
            fields.append({"label": lbl, "value": v})
    numbers: list[dict[str, str]] = []
    if qid_m:
        q = qid_m.group(1)
        numbers.append({"kind": "wikidata", "norm": q.lower(), "verbatim": q, "how": "stated"})
    source = {
        "name": "Metropolitan Museum of Art Open Access",
        "ref": acc_no or obj_id,
        "url": f"https://www.metmuseum.org/art/collection/search/{obj_id}",
        "licence": "CC0 1.0 Universal (Metropolitan Museum of Art)",
    }
    return {
        "id": rid, "kind": "met_open", "kind_label": "Met Open Access artwork",
        "title": title, "artist": artist, "source": source, "fields": fields,
        "numbers": numbers, "size": dims,
    }, ulans


def parse_cleveland_item(item: Mapping[str, Any]) -> dict[str, Any] | None:
    """Parse one Cleveland Museum of Art CC0 JSON item with non-empty provenance."""
    prov_list = item.get("provenance")
    if not isinstance(prov_list, list) or not prov_list:
        return None
    oid = str(item.get("id") or "").strip()
    if not oid:
        return None
    prov_lines = []
    for p in prov_list:
        if isinstance(p, Mapping):
            desc = str(p.get("description") or "").strip()
            dt = str(p.get("dates") or "").strip()
            if desc:
                prov_lines.append(f"{desc} ({dt})" if dt else desc)
    if not prov_lines:
        return None

    creators = item.get("creators") if isinstance(item.get("creators"), list) else []
    artist = "; ".join(str(c.get("description") or "").strip() for c in creators if isinstance(c, Mapping) and c.get("description"))
    title = str(item.get("title") or f"Cleveland object {oid}").strip()
    acc = str(item.get("accession_number") or "").strip()
    dims = str(item.get("measurements") or "").strip()
    fields = [{"label": "Institution", "value": "Cleveland Museum of Art"}]
    for lbl, val in (
        ("Accession number", acc),
        ("Object type", str(item.get("type") or "").strip()),
        ("Date", str(item.get("creation_date") or "").strip()),
        ("Technique", str(item.get("technique") or "").strip()),
        ("Dimensions", dims),
        ("Credit line", str(item.get("creditline") or "").strip()),
        ("Provenance", "\n".join(prov_lines)[:4000]),
    ):
        if val:
            fields.append({"label": lbl, "value": val})
    source = {
        "name": "Cleveland Museum of Art Open Access",
        "ref": acc or oid,
        "url": str(item.get("url") or f"https://www.clevelandart.org/art/{acc or oid}"),
        "licence": "CC0 1.0 Universal (Cleveland Museum of Art)",
    }
    images: list[dict[str, str]] = []
    if item.get("share_license_status") in (None, "", "CC0"):
        imgs_obj = item.get("images")
        web_url = str(((imgs_obj.get("web") or {}).get("url") if isinstance(imgs_obj, Mapping) else "") or "").strip()
        if web_url.startswith("http://"):
            web_url = "https://" + web_url[7:]
        if web_url.startswith("https://"):
            images.append({
                "file": "",
                "url": web_url,
                "caption": title,
                "source": source["name"],
                "rights": "CC0 1.0 Public Domain",
            })
    return {
        "id": f"cma_open:{oid}", "kind": "cleveland_open", "kind_label": "Cleveland Museum of Art record",
        "title": title, "artist": artist, "source": source, "fields": fields,
        "numbers": [], "size": dims, "images": images,
    }


def parse_aic_item(item: Mapping[str, Any]) -> dict[str, Any] | None:
    """Parse one Art Institute of Chicago CC0 JSON item (omits CC BY 4.0 ``description``)."""
    prov = str(item.get("provenance_text") or "").strip()
    if not prov:
        return None
    oid = str(item.get("id") or "").strip()
    if not oid:
        return None
    title = str(item.get("title") or f"AIC object {oid}").strip()
    artist_raw = str(item.get("artist_title") or item.get("artist_display") or "").strip()
    artist = artist_raw.splitlines()[0] if artist_raw else ""
    acc = str(item.get("main_reference_number") or "").strip()
    dims = str(item.get("dimensions") or "").strip()
    fields = [{"label": "Institution", "value": "Art Institute of Chicago"}]
    for lbl, val in (
        ("Accession number", acc),
        ("Object type", str(item.get("artwork_type_title") or "").strip()),
        ("Date", str(item.get("date_display") or "").strip()),
        ("Medium", str(item.get("medium_display") or "").strip()),
        ("Dimensions", dims),
        ("Credit line", str(item.get("credit_line") or "").strip()),
        ("Provenance", prov[:4000]),
    ):
        if val:
            fields.append({"label": lbl, "value": val})
    source = {
        "name": "Art Institute of Chicago Open Data",
        "ref": acc or oid,
        "url": f"https://www.artic.edu/artworks/{oid}",
        "licence": "CC0 1.0 Universal (Art Institute of Chicago; CC BY description omitted)",
    }
    images: list[dict[str, str]] = []
    image_id = str(item.get("image_id") or "").strip()
    if image_id and item.get("is_public_domain") is True:
        images.append({
            "file": "",
            "url": f"https://www.artic.edu/iiif/2/{image_id}/full/600,/0/default.jpg",
            "caption": title,
            "source": source["name"],
            "rights": "CC0 1.0 Public Domain",
        })
    return {
        "id": f"aic_open:{oid}", "kind": "aic_open", "kind_label": "Art Institute of Chicago record",
        "title": title, "artist": artist, "source": source, "fields": fields,
        "numbers": [], "size": dims, "images": images,
    }


def parse_smk_item(item: Mapping[str, Any]) -> dict[str, Any] | None:
    """Parse one SMK Copenhagen item strictly when ``public_domain`` is True and provenance exists."""
    if item.get("public_domain") is not True:
        return None
    hist = str(item.get("object_history_note") or "").strip()
    if not hist:
        return None
    oid = str(item.get("object_number") or item.get("id") or "").strip()
    if not oid:
        return None
    titles = item.get("titles") if isinstance(item.get("titles"), list) else []
    title = next((str(t.get("title")).strip() for t in titles if isinstance(t, Mapping) and t.get("title")), f"SMK {oid}")
    artists = item.get("artist") if isinstance(item.get("artist"), list) else []
    artist = "; ".join(str(a).strip() for a in artists if a)
    fields = [
        {"label": "Institution", "value": "Statens Museum for Kunst, Copenhagen"},
        {"label": "Inventory number", "value": oid},
        {"label": "Provenance", "value": hist[:4000]},
    ]
    if item.get("credit_line"):
        cl = item["credit_line"]
        fields.append({"label": "Credit line", "value": "; ".join(cl) if isinstance(cl, list) else str(cl)})
    source = {
        "name": "Statens Museum for Kunst (SMK) Open Data",
        "ref": oid,
        "url": f"https://open.smk.dk/artwork/image/{oid}",
        "licence": "CC0 / Public Domain (SMK Copenhagen, public_domain=true)",
    }
    images: list[dict[str, str]] = []
    img_url = str(item.get("image_thumbnail") or "").strip()
    if not img_url and item.get("image_iiif_info"):
        img_url = str(item["image_iiif_info"]).replace("/info.json", "/full/!600,600/0/default.jpg").strip()
    if img_url.startswith("http://"):
        img_url = "https://" + img_url[7:]
    if img_url.startswith("https://"):
        images.append({
            "file": "",
            "url": img_url,
            "caption": title,
            "source": "SMK — Statens Museum for Kunst",
            "rights": "CC0 1.0 Public Domain",
        })
    return {
        "id": f"smk_open:{oid}", "kind": "smk_open", "kind_label": "SMK Copenhagen artwork",
        "title": title, "artist": artist, "source": source, "fields": fields,
        "numbers": [], "size": "", "images": images,
    }


# ---- Incremental Akmon Source Adapters ----

class MetOpenAccessSource:
    """Akmon adapter for Met Open Access (CC0 1.0): Getty ULAN authorities + Wikidata artworks."""

    name = "system:verso_met_openaccess"
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, raw_root: Any) -> None:
        self.deployment = deployment
        self.csv_path = Path(str(raw_root)) / "met_openaccess" / "MetObjects.csv"
        self.change_probe = ContentHashProbe(
            content_items=self._files,
            config={"name": self.name, "csv": str(self.csv_path)},
            emit_targets=[sys.modules[__name__]],
        )

    def _files(self) -> list[tuple[str, Path]]:
        return [("MetObjects.csv", self.csv_path)] if self.csv_path.is_file() else []

    def run(self, run_id: Any, *, mode: str = "cursor", **_: Any) -> SourceRun:
        if not self.csv_path.is_file():
            return SourceRun(facts=[], completed_scope=True, next_cursor={}, run_mode=mode)
        rev = _file_sha(self.csv_path)

        def _stream() -> Iterator[NodeFact | EdgeFact]:
            yield _place_fact("met", rev=rev)
            seen_ulans: set[str] = set()
            with self.csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
                for row in csv.DictReader(fh):
                    rec, ulans = parse_met_row(row)
                    for uid, aname in ulans:
                        if uid not in seen_ulans:
                            seen_ulans.add(uid)
                            uri = f"http://vocab.getty.edu/ulan/{uid}"
                            yield NodeFact(
                                node_id=f"authority:ulan:{uid}",
                                subtype="authority_entity",
                                attrs={
                                    "scheme": "ulan",
                                    "external_id": uid,
                                    "entity_class": "person",
                                    "preferred_label": aname[:300],
                                    "canonical_uri": uri,
                                    "release_id": "met-openaccess-cc0",
                                    "source_uri": uri,
                                    "rights": "Getty ULAN (stated in Metropolitan Museum of Art CC0 Open Access)",
                                    "alt_labels_json": json.dumps([{"language": "en", "label": aname[:300], "kind": "preferred"}], ensure_ascii=False),
                                },
                                source_record_id={"authority": f"ulan:{uid}"},
                                source_revision={"content_hash": rev},
                            )
                    if rec is not None:
                        yield _record_node_fact(
                            rid=rec["id"], kind=rec["kind"], kind_label=rec["kind_label"],
                            title=rec["title"], artist=rec["artist"], source=rec["source"],
                            fields=rec["fields"], numbers=rec["numbers"], rev=rev, size=rec["size"],
                            images=rec.get("images"),
                        )

        return dataclasses.replace(
            SourceRun(facts=_stream(), completed_scope=True, next_cursor={}, run_mode=mode),
            applied_raw_token=self.change_probe.token_from_item_hashes({"MetObjects.csv": rev}),
            applied_token_scope="global",
            applied_token_authority="exact",
        )


class ClevelandOpenAccessSource:
    """Akmon adapter for Cleveland Museum of Art CC0 records with provenance."""

    name = "system:verso_cleveland_openaccess"
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, raw_root: Any) -> None:
        self.deployment = deployment
        self.json_path = Path(str(raw_root)) / "cleveland_openaccess" / "data.json"
        self.change_probe = ContentHashProbe(
            content_items=self._files,
            config={"name": self.name, "json": str(self.json_path)},
            emit_targets=[sys.modules[__name__]],
        )

    def _files(self) -> list[tuple[str, Path]]:
        return [("data.json", self.json_path)] if self.json_path.is_file() else []

    def run(self, run_id: Any, *, mode: str = "cursor", **_: Any) -> SourceRun:
        if not self.json_path.is_file():
            return SourceRun(facts=[], completed_scope=True, next_cursor={}, run_mode=mode)
        rev = _file_sha(self.json_path)

        def _stream() -> Iterator[NodeFact | EdgeFact]:
            yield _place_fact("cleveland", rev=rev)
            data = json.loads(self.json_path.read_text(encoding="utf-8"))
            for item in data:
                rec = parse_cleveland_item(item)
                if rec is not None:
                    yield _record_node_fact(
                        rid=rec["id"], kind=rec["kind"], kind_label=rec["kind_label"],
                        title=rec["title"], artist=rec["artist"], source=rec["source"],
                        fields=rec["fields"], numbers=rec["numbers"], rev=rev, size=rec["size"],
                    )

        return dataclasses.replace(
            SourceRun(facts=_stream(), completed_scope=True, next_cursor={}, run_mode=mode),
            applied_raw_token=self.change_probe.token_from_item_hashes({"data.json": rev}),
            applied_token_scope="global",
            applied_token_authority="exact",
        )


class AicOpenAccessSource:
    """Akmon adapter for Art Institute of Chicago CC0 artworks with provenance_text."""

    name = "system:verso_aic_openaccess"
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, raw_root: Any) -> None:
        self.deployment = deployment
        self.tar_path = Path(str(raw_root)) / "aic_dump" / "artic-api-data.tar.bz2"
        self.change_probe = ContentHashProbe(
            content_items=self._files,
            config={"name": self.name, "tar": str(self.tar_path)},
            emit_targets=[sys.modules[__name__]],
        )

    def _files(self) -> list[tuple[str, Path]]:
        return [("artic-api-data.tar.bz2", self.tar_path)] if self.tar_path.is_file() else []

    def run(self, run_id: Any, *, mode: str = "cursor", **_: Any) -> SourceRun:
        if not self.tar_path.is_file():
            return SourceRun(facts=[], completed_scope=True, next_cursor={}, run_mode=mode)
        rev = _file_sha(self.tar_path)

        def _stream() -> Iterator[NodeFact | EdgeFact]:
            yield _place_fact("aic", rev=rev)
            with tarfile.open(self.tar_path, "r:bz2") as tf:
                for member in tf:
                    if not member.isfile() or not member.name.endswith(".json") or "/artworks/" not in member.name:
                        continue
                    fh = tf.extractfile(member)
                    if fh is None:
                        continue
                    try:
                        obj = json.loads(fh.read().decode("utf-8"))
                    except Exception:
                        continue
                    rec = parse_aic_item(obj)
                    if rec is not None:
                        yield _record_node_fact(
                            rid=rec["id"], kind=rec["kind"], kind_label=rec["kind_label"],
                            title=rec["title"], artist=rec["artist"], source=rec["source"],
                            fields=rec["fields"], numbers=rec["numbers"], rev=rev, size=rec["size"],
                            images=rec.get("images"),
                        )

        return dataclasses.replace(
            SourceRun(facts=_stream(), completed_scope=True, next_cursor={}, run_mode=mode),
            applied_raw_token=self.change_probe.token_from_item_hashes({"artic-api-data.tar.bz2": rev}),
            applied_token_scope="global",
            applied_token_authority="exact",
        )


class SmkPublicDomainSource:
    """Akmon adapter for SMK Copenhagen public_domain=true artworks with object_history_note."""

    name = "system:verso_smk_public_domain"
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, raw_root: Any) -> None:
        self.deployment = deployment
        self.pages_dir = Path(str(raw_root)) / "smk_full" / "pages"
        self.change_probe = ContentHashProbe(
            content_items=self._files,
            config={"name": self.name, "pages": str(self.pages_dir)},
            emit_targets=[sys.modules[__name__]],
        )

    def _files(self) -> list[tuple[str, Path]]:
        if not self.pages_dir.is_dir():
            return []
        return [(p.name, p) for p in sorted(self.pages_dir.glob("*.json*"))]

    def run(self, run_id: Any, *, mode: str = "cursor", **_: Any) -> SourceRun:
        files = self._files()
        if not files:
            return SourceRun(facts=[], completed_scope=True, next_cursor={}, run_mode=mode)
        hashes = {k: _file_sha(p) for k, p in files}

        def _stream() -> Iterator[NodeFact | EdgeFact]:
            yield _place_fact("smk", rev=next(iter(hashes.values())))
            for name, path in files:
                rev = hashes[name]
                raw = gzip.open(path, "rt", encoding="utf-8").read() if path.suffix == ".gz" else path.read_text(encoding="utf-8")
                data = json.loads(raw)
                items = data.get("items") if isinstance(data, dict) else (data if isinstance(data, list) else [])
                for it in items:
                    rec = parse_smk_item(it)
                    if rec is not None:
                        yield _record_node_fact(
                            rid=rec["id"], kind=rec["kind"], kind_label=rec["kind_label"],
                            title=rec["title"], artist=rec["artist"], source=rec["source"],
                            fields=rec["fields"], numbers=rec["numbers"], rev=rev, size=rec["size"],
                            images=rec.get("images"),
                        )

        return dataclasses.replace(
            SourceRun(facts=_stream(), completed_scope=True, next_cursor={}, run_mode=mode),
            applied_raw_token=self.change_probe.token_from_item_hashes(hashes),
            applied_token_scope="global",
            applied_token_authority="exact",
        )


class RkdCollectorsSource:
    """Akmon adapter for RKD Netherlands collectors (ODC-By 1.0, deep links to data.rkd.nl)."""

    name = "system:verso_rkd_collectors"
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, raw_root: Any) -> None:
        self.deployment = deployment
        self.nt_path = Path(str(raw_root)) / "rkd_kg" / "collectors.nt.gz"
        self.change_probe = ContentHashProbe(
            content_items=self._files,
            config={"name": self.name, "nt": str(self.nt_path)},
            emit_targets=[sys.modules[__name__]],
        )

    def _files(self) -> list[tuple[str, Path]]:
        return [("collectors.nt.gz", self.nt_path)] if self.nt_path.is_file() else []

    def run(self, run_id: Any, *, mode: str = "cursor", **_: Any) -> SourceRun:
        if not self.nt_path.is_file():
            return SourceRun(facts=[], completed_scope=True, next_cursor={}, run_mode=mode)
        rev = _file_sha(self.nt_path)

        def _stream() -> Iterator[NodeFact]:
            # Map appellation genid -> name, and collector entity -> appellation genid
            labels: dict[str, str] = {}
            entity_app: dict[str, str] = {}
            with gzip.open(self.nt_path, "rt", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    m_lit = _NT_LIT_RE.match(line)
                    if m_lit:
                        subj, pred, obj = m_lit.groups()
                        if pred.endswith("P190_has_symbolic_content") or pred.endswith("label") or pred.endswith("name"):
                            try:
                                val = obj.encode("utf-8").decode("unicode_escape")
                            except Exception:
                                val = obj
                            if len(val.strip()) >= 2:
                                labels.setdefault(subj, val.strip())
                        continue
                    m_uri = _NT_URI_RE.match(line)
                    if m_uri:
                        subj, pred, obj = m_uri.groups()
                        if pred.endswith("P1_is_identified_by") and "data.rkd.nl/" in subj and ".well-known" not in subj:
                            entity_app.setdefault(subj, obj)

            seen_rids: set[str] = set()
            for ent_uri, app_uri in entity_app.items():
                name = labels.get(app_uri) or labels.get(ent_uri) or ""
                if not name or len(name) < 2:
                    continue
                tail = ent_uri.rstrip("/").rsplit("/", 1)[-1]
                rid = f"rkd_collector:{tail}"
                if rid in seen_rids:
                    continue
                seen_rids.add(rid)
                source = {
                    "name": "RKD – Netherlands Institute for Art History (RKD Knowledge Graph)",
                    "ref": f"RKD {tail}",
                    "url": ent_uri,
                    "licence": "ODC-By 1.0 (RKD – Netherlands Institute for Art History)",
                    "credit": "RKD – Netherlands Institute for Art History (ODC-By 1.0)",
                }
                yield _record_node_fact(
                    rid=rid, kind="rkd_collector", kind_label="RKD collector profile",
                    title=name, artist="", source=source,
                    fields=[
                        {"label": "Collector", "value": name},
                        {"label": "RKD URI", "value": ent_uri},
                    ],
                    numbers=[], rev=rev,
                )

        return dataclasses.replace(
            SourceRun(facts=_stream(), completed_scope=True, next_cursor={}, run_mode=mode),
            applied_raw_token=self.change_probe.token_from_item_hashes({"collectors.nt.gz": rev}),
            applied_token_scope="global",
            applied_token_authority="exact",
        )
