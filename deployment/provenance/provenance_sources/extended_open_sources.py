"""Streaming Akmon-native adapters for large open cultural heritage corpora on disk:

1. **RijksmuseumLidoSource** (`rijksmuseum_lido2020/202001-rma-lido-collection.zip`, CC0 1.0):
   Streams the 12.4 GB LIDO XML directly from the zip archive in O(1) memory, extracting
   paintings, sculptures, and provenance/NK-bearing artworks with full acquisition and
   previous-owner notes.
2. **SmithsonianArchivesSource** (`smithsonian_archives/{aaa,fsa}/`, CC0):
   Streams EDAN JSONL files (strictly filtered to `metadata_usage.access == "CC0"`),
   extracting art-market, dealer, collector, gallery, wartime, and provenance archival
   finding-aid entries (e.g., Archives of American Art dealer/collector papers & Freer
   Asian-art provenance folders).
3. **ArcoIccdArtSource** (`arco_iccd/arco-knowledge-graph.tar.gz`, CC BY-SA 4.0):
   Streams the 48.7 GB ArCo N-Triples file directly out of the compressed tarball without
   unpacking, extracting Italian fine-art records (`HistoricOrArtisticProperty`) with
   acquisition / provenance / title metadata and strict CC BY-SA 4.0 attribution.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Iterator

try:
    from okg.substrate.library.sources.base import EdgeFact, NodeFact, SourceRun
except ModuleNotFoundError:  # pragma: no cover - lightweight test envs without akmon submodule
    from dataclasses import dataclass, field

    @dataclass
    class NodeFact:  # type: ignore[no-redef]
        node_id: str
        subtype: str
        attrs: dict[str, Any] = field(default_factory=dict)
        source_record_id: dict[str, Any] = field(default_factory=dict)
        source_revision: dict[str, Any] = field(default_factory=dict)

    @dataclass
    class EdgeFact:  # type: ignore[no-redef]
        src: str
        dst: str
        edge_type: str
        attrs: dict[str, Any] = field(default_factory=dict)
        source_record_id: dict[str, Any] = field(default_factory=dict)
        source_revision: dict[str, Any] = field(default_factory=dict)

    @dataclass
    class SourceRun:  # type: ignore[no-redef]
        facts: list[Any] = field(default_factory=list)


_LIDO_NS = "{http://www.lido-schema.org}"
_NK_RE = re.compile(r"\bNK\s*[-.]?\s*(\d{1,4})\b", re.I)
_YEAR_RE = re.compile(r"\b(1[4-9]\d{2}|20[0-2]\d)\b")

_RIJKS_FINE_TYPES = frozenset({
    "painting", "schilderij", "sculpture", "beeldhouwwerk", "tapestry", "wandtapijt",
    "miniature", "miniatuur", "altarpiece", "altaarstuk", "panel", "paneel",
    "pastel", "watercolor", "aquarel", "portrait miniature",
})
_RIJKS_WAR_CUE = re.compile(
    r"\b(?:nk\s*\d+|goudstikker|katz|miedl|haberstock|b[öo]hler|linz|g[öo]ring|munich|"
    r"m[üu]nchen|stichting\s+nederlands\s+kunstbezit|snk\b|dienst\s+voor\s+['’]s\s+rijks|"
    r"recuperat|restitut|looted|confiscat|193[3-9]|194[0-9])\b",
    re.I,
)

_SI_PROV_CUE = re.compile(
    r"\b(?:knoedler|duveen|seligmann|wildenstein|rosenberg|durand-ruel|goudstikker|"
    r"haberstock|b[öo]hler|brummer|newman|schaeffer|buchholz|valentin|nieren|stieglitz|"
    r"monuments\s+men|mf\s*aa|collecting\s+point|munich|wiesbaden|restitution|spoliation|"
    r"looted|provenance|art\s+dealer|gallery\s+records|auction\s+catalog|stock\s+book|"
    r"collector\s+papers|nazi|world\s+war\s+ii|193[3-9]|194[0-6])\b",
    re.I,
)

_NT_LINE_RE = re.compile(r'^<([^>]+)>\s+<([^>]+)>\s+(?:"((?:[^"\\]|\\.)*)"(?:@[a-zA-Z-]+|\^\^<[^>]+>)?|<([^>]+)>)\s*\.\s*$')
_ARCO_KEEP_PREDS = frozenset({
    "http://www.w3.org/2000/01/rdf-schema#label",
    "http://purl.org/dc/elements/1.1/title",
    "http://purl.org/dc/elements/1.1/creator",
    "http://purl.org/dc/elements/1.1/date",
    "http://purl.org/dc/elements/1.1/type",
    "http://purl.org/dc/elements/1.1/subject",
    "https://w3id.org/arco/ontology/context-description/hasAcquisition",
    "https://w3id.org/arco/ontology/context-description/acquisitionNote",
    "https://w3id.org/arco/ontology/context-description/historicalInformation",
    "https://w3id.org/arco/ontology/arco/uniqueIdentifier",
    "https://w3id.org/italia/onto/l0/description",
})


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _text(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return " ".join("".join(el.itertext()).split()).strip()


def parse_rijksmuseum_lido_element(elem: ET.Element) -> dict[str, Any] | None:
    """Parse one ``<lido:lido>`` element; return record dict if painting/sculpture or wartime-provenance relevant."""
    rec_id_raw = _text(elem.find(f"{_LIDO_NS}lidoRecID"))
    pub_id = _text(elem.find(f"{_LIDO_NS}objectPublishedID"))
    if not rec_id_raw:
        return None
    slug = rec_id_raw.split("/")[-1].strip()
    if not slug:
        return None

    work_types: list[str] = []
    for wt in elem.findall(f".//{_LIDO_NS}objectWorkType/{_LIDO_NS}term"):
        t = _text(wt).lower()
        if t:
            work_types.append(t)

    # Titles (prefer English, fallback Dutch)
    title_en = title_any = ""
    for tv in elem.findall(f".//{_LIDO_NS}titleSet/{_LIDO_NS}appellationValue"):
        t = _text(tv)
        if not t:
            continue
        if not title_any:
            title_any = t
        lang = tv.attrib.get("{http://www.w3.org/XML/1998/namespace}lang", "")
        if lang == "en" and not title_en:
            title_en = t
    title = title_en or title_any or slug

    # Object number / inventory number
    inv_no = ""
    for wid in elem.findall(f".//{_LIDO_NS}workID"):
        v = _text(wid)
        if v:
            inv_no = v
            break

    # Events: production (artist + date) and acquisition (provenance/previous owners/NK)
    artist = ""
    date_txt = ""
    acq_notes: list[str] = []
    for ev in elem.findall(f".//{_LIDO_NS}event"):
        et_terms = " ".join(_text(t).lower() for t in ev.findall(f".//{_LIDO_NS}eventType/{_LIDO_NS}term"))
        if "production" in et_terms or "vervaardiging" in et_terms:
            if not artist:
                for an in ev.findall(f".//{_LIDO_NS}nameActorSet/{_LIDO_NS}appellationValue"):
                    av = _text(an)
                    if av and av.lower() not in ("anoniem", "anonymous", "unknown"):
                        artist = av
                        break
            if not date_txt:
                date_txt = _text(ev.find(f".//{_LIDO_NS}eventDate/{_LIDO_NS}displayDate"))
        elif "acquisition" in et_terms or "acquisitie" in et_terms or "provenance" in et_terms:
            desc = _text(ev.find(f".//{_LIDO_NS}eventDescriptionSet/{_LIDO_NS}descriptiveNoteValue"))
            dt_v = _text(ev.find(f".//{_LIDO_NS}eventDate/{_LIDO_NS}displayDate"))
            actors = [_text(a) for a in ev.findall(f".//{_LIDO_NS}nameActorSet/{_LIDO_NS}appellationValue") if _text(a)]
            parts = [p for p in (dt_v, "; ".join(actors[:3]), desc) if p]
            if parts:
                acq_notes.append(" — ".join(parts))

    prov_txt = " | ".join(acq_notes)[:1500]
    is_fine = any(wt in _RIJKS_FINE_TYPES for wt in work_types)
    has_war = bool(_RIJKS_WAR_CUE.search(f"{inv_no} {prov_txt}"))
    if not is_fine and not has_war:
        return None

    numbers: list[dict[str, str]] = []
    seen_n: set[tuple[str, str]] = set()
    for m in _NK_RE.finditer(f"{inv_no} {prov_txt}"):
        k = ("nk", m.group(1))
        if k not in seen_n:
            seen_n.add(k)
            numbers.append({"kind": "nk", "norm": k[1], "verbatim": m.group(0), "how": "stated"})

    rid = f"rijks:{inv_no.replace(' ', '_') or slug}"
    url = pub_id if pub_id.startswith("http") else f"https://www.rijksmuseum.nl/en/collection/{inv_no or slug}"
    fields: list[dict[str, str]] = [{"label": "Institution", "value": "Rijksmuseum Amsterdam"}]
    if inv_no:
        fields.append({"label": "Inventory number", "value": inv_no})
    if work_types:
        fields.append({"label": "Object type", "value": ", ".join(dict.fromkeys(work_types[:3]))})
    if date_txt:
        fields.append({"label": "Date", "value": date_txt})
    if prov_txt:
        fields.append({"label": "Provenance", "value": prov_txt})

    source_obj = {
        "name": "Rijksmuseum Amsterdam (LIDO CC0)",
        "ref": inv_no or slug,
        "url": url,
        "licence": "CC0 1.0 Public Domain Dedication",
    }
    body = {
        "id": rid,
        "kind": "rijksmuseum_lido",
        "kind_label": "Rijksmuseum painting & provenance",
        "title": title[:400],
        "artist": artist[:250],
        "source": source_obj,
        "fields": fields,
        "numbers": numbers,
    }
    return {
        "record_id": rid,
        "title": title[:500],
        "artist": artist[:300],
        "source": source_obj,
        "body": body,
        "numbers": numbers,
    }


class RijksmuseumLidoSource:
    """Streaming CC0 Rijksmuseum LIDO adapter (paintings, sculptures, and NK/wartime provenance)."""

    name = "rijksmuseum_lido"

    def __init__(self, *, deployment: str = "provenance", raw_root: Path, max_records: int = 35_000) -> None:
        self.deployment = deployment
        self.raw_root = raw_root
        self.max_records = max_records

    def run(self, run_id: str) -> SourceRun:
        zip_path = self.raw_root / "rijksmuseum_lido2020" / "202001-rma-lido-collection.zip"
        facts: list[NodeFact | EdgeFact] = []
        if not zip_path.is_file():
            return SourceRun(facts=facts)

        seen_ids: set[str] = set()
        with zipfile.ZipFile(zip_path) as zf:
            xml_name = zf.namelist()[0]
            with zf.open(xml_name) as fh:
                for _ev, elem in ET.iterparse(fh, events=("end",)):
                    if elem.tag != f"{_LIDO_NS}lido":
                        continue
                    rec = parse_rijksmuseum_lido_element(elem)
                    elem.clear()
                    if not rec or rec["record_id"] in seen_ids:
                        continue
                    seen_ids.add(rec["record_id"])
                    src = rec["source"]
                    facts.append(
                        NodeFact(
                            node_id=f"provrec:{rec['record_id']}",
                            subtype="provenance_record",
                            attrs={
                                "record_id": rec["record_id"],
                                "kind": "rijksmuseum_lido",
                                "kind_label": "Rijksmuseum painting & provenance",
                                "title": rec["title"],
                                "artist": rec["artist"],
                                "source_name": src["name"],
                                "source_ref": src["ref"],
                                "source_url": src["url"],
                                "licence": src["licence"],
                                "has_image": "false",
                                "picture_file": "",
                                "body_json": json.dumps(rec["body"], ensure_ascii=False),
                                "numbers_json": json.dumps(rec["numbers"], ensure_ascii=False),
                            },
                            source_record_id={"record_id": rec["record_id"]},
                            source_revision={"v": "rijks_lido_v1"},
                        )
                    )
                    if len(facts) >= self.max_records:
                        break
        return SourceRun(facts=facts)


def parse_smithsonian_edan_line(obj: dict[str, Any], *, unit: str) -> dict[str, Any] | None:
    """Parse one Smithsonian Open Access EDAN JSONL object; strictly requires CC0 usage & provenance relevance."""
    content = obj.get("content") if isinstance(obj.get("content"), dict) else {}
    usage = content.get("metadata_usage") or (content.get("descriptiveNonRepeating") or {}).get("metadata_usage") or {}
    if isinstance(usage, dict) and str(usage.get("access") or "").upper() != "CC0":
        return None
    title = str(obj.get("title") or content.get("title") or "").strip()
    if not title:
        return None
    ft = content.get("freetext") if isinstance(content.get("freetext"), dict) else {}

    def _ft_vals(key: str) -> list[str]:
        items = ft.get(key) or []
        return [str(x.get("content") or "").strip() for x in items if isinstance(x, dict) and x.get("content")]

    set_names = _ft_vals("setName")
    names = _ft_vals("name")
    dates = _ft_vals("unitdate")
    notes = _ft_vals("notes")
    obj_types = _ft_vals("objectType")
    blob = " ".join([title] + set_names + names + dates + notes[:3])
    if not _SI_PROV_CUE.search(blob):
        return None

    raw_id = str(obj.get("id") or content.get("record_id") or _sha16(title)).strip()
    rid = f"smithsonian:{unit}:{raw_id}"
    url = str(content.get("record_link") or obj.get("url") or "").strip()
    if url and not url.startswith("http"):
        url = f"https://www.si.edu/object/{url}"

    fields: list[dict[str, str]] = [
        {"label": "Repository", "value": "Archives of American Art (Smithsonian)" if unit == "aaa" else "Freer/Sackler Archives (Smithsonian)"},
    ]
    if set_names:
        fields.append({"label": "Collection", "value": "; ".join(set_names[:2])})
    if names:
        fields.append({"label": "Names", "value": "; ".join(names[:4])})
    if dates:
        fields.append({"label": "Date", "value": "; ".join(dates[:2])})
    if obj_types:
        fields.append({"label": "Object type", "value": "; ".join(obj_types[:2])})
    if notes:
        fields.append({"label": "Archival note", "value": " ".join(notes[:2])[:800]})

    source_obj = {
        "name": f"Smithsonian Open Access ({unit.upper()} CC0)",
        "ref": raw_id,
        "url": url,
        "licence": "CC0 1.0 Public Domain Dedication",
    }
    body = {
        "id": rid,
        "kind": "smithsonian_archive",
        "kind_label": "Smithsonian archival finding aid",
        "title": title[:400],
        "artist": (names[0] if names else "")[:250],
        "source": source_obj,
        "fields": fields,
        "numbers": [],
    }
    return {
        "record_id": rid,
        "title": title[:500],
        "artist": (names[0] if names else "")[:300],
        "source": source_obj,
        "body": body,
    }


class SmithsonianArchivesSource:
    """Streaming CC0 Smithsonian Open Access (AAA + FSA) art-market & provenance finding aids."""

    name = "smithsonian_archives"

    def __init__(self, *, deployment: str = "provenance", raw_root: Path, units: tuple[str, ...] = ("aaa", "fsa"), max_records: int = 25_000) -> None:
        self.deployment = deployment
        self.raw_root = raw_root
        self.units = units
        self.max_records = max_records

    def run(self, run_id: str) -> SourceRun:
        facts: list[NodeFact | EdgeFact] = []
        seen: set[str] = set()
        for unit in self.units:
            udir = self.raw_root / "smithsonian_archives" / unit
            if not udir.is_dir():
                continue
            for fp in sorted(udir.iterdir()):
                if not fp.is_file() or fp.name in ("UNIT-DONE", "index.txt", "SHA256SUMS"):
                    continue
                opener = (lambda p=fp: gzip.open(p, "rt", encoding="utf-8", errors="replace")) if fp.suffix == ".gz" else (lambda p=fp: p.open("r", encoding="utf-8", errors="replace"))
                with opener() as fh:
                    for line in fh:
                        if not line.strip():
                            continue
                        try:
                            obj = json.loads(line)
                        except Exception:
                            continue
                        rec = parse_smithsonian_edan_line(obj, unit=unit)
                        if not rec or rec["record_id"] in seen:
                            continue
                        seen.add(rec["record_id"])
                        src = rec["source"]
                        facts.append(
                            NodeFact(
                                node_id=f"provrec:{rec['record_id']}",
                                subtype="provenance_record",
                                attrs={
                                    "record_id": rec["record_id"],
                                    "kind": "smithsonian_archive",
                                    "kind_label": "Smithsonian archival finding aid",
                                    "title": rec["title"],
                                    "artist": rec["artist"],
                                    "source_name": src["name"],
                                    "source_ref": src["ref"],
                                    "source_url": src["url"],
                                    "licence": src["licence"],
                                    "has_image": "false",
                                    "picture_file": "",
                                    "body_json": json.dumps(rec["body"], ensure_ascii=False),
                                    "numbers_json": "[]",
                                },
                                source_record_id={"record_id": rec["record_id"]},
                                source_revision={"v": "si_cc0_v1"},
                            )
                        )
                        if len(facts) >= self.max_records:
                            return SourceRun(facts=facts)
        return SourceRun(facts=facts)


class ArcoIccdArtSource:
    """Zero-unpack streaming ArCo / ICCD Italian fine-art provenance adapter (CC BY-SA 4.0)."""

    name = "arco_iccd"

    def __init__(self, *, deployment: str = "provenance", raw_root: Path, max_records: int = 15_000, max_lines: int = 8_000_000) -> None:
        self.deployment = deployment
        self.raw_root = raw_root
        self.max_records = max_records
        self.max_lines = max_lines

    def run(self, run_id: str) -> SourceRun:
        tar_path = self.raw_root / "arco_iccd" / "arco-knowledge-graph.tar.gz"
        facts: list[NodeFact | EdgeFact] = []
        if not tar_path.is_file():
            return SourceRun(facts=facts)

        # Stream-extract HistoricOrArtisticProperty triples using fast system tar+gzip pipe
        proc = subprocess.Popen(
            ["tar", "-xzOf", str(tar_path), "arco-knowledge-graph/arco-dataset.nt"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        by_subj: dict[str, dict[str, str]] = {}
        try:
            assert proc.stdout is not None
            for idx, line in enumerate(proc.stdout, 1):
                if idx > self.max_lines and len(by_subj) >= self.max_records:
                    break
                if "/HistoricOrArtisticProperty/" not in line:
                    continue
                m = _NT_LINE_RE.match(line)
                if not m:
                    continue
                subj, pred, lit, obj_uri = m.groups()
                if "/HistoricOrArtisticProperty/" not in subj or pred not in _ARCO_KEEP_PREDS:
                    continue
                val = (lit or obj_uri or "").replace('\\"', '"').strip()
                if not val:
                    continue
                slot = by_subj.setdefault(subj, {})
                if pred.endswith("#label") and "label" not in slot:
                    slot["label"] = val
                elif pred.endswith("/title") and "title" not in slot:
                    slot["title"] = val
                elif pred.endswith("/creator") and "creator" not in slot:
                    slot["creator"] = val
                elif pred.endswith("/date") and "date" not in slot:
                    slot["date"] = val
                elif pred.endswith("/description") and "desc" not in slot:
                    slot["desc"] = val[:600]
                elif pred.endswith("/historicalInformation") and "hist" not in slot:
                    slot["hist"] = val[:800]
                elif pred.endswith("/acquisitionNote") and "acq" not in slot:
                    slot["acq"] = val[:600]
                elif pred.endswith("/uniqueIdentifier"):
                    slot["uid"] = val
                if len(by_subj) >= self.max_records * 2:
                    break
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()

        for subj, slot in by_subj.items():
            title = slot.get("title") or slot.get("label")
            if not title:
                continue
            uid = slot.get("uid") or subj.rstrip("/").split("/")[-1]
            rid = f"arco:{uid}"
            fields: list[dict[str, str]] = [{"label": "Catalogue", "value": "ICCD ArCo (Italian Cultural Heritage)"}]
            for k, lbl in (("date", "Date"), ("acq", "Acquisition"), ("hist", "Historical note"), ("desc", "Description")):
                if slot.get(k):
                    fields.append({"label": lbl, "value": slot[k]})
            source_obj = {
                "name": "ArCo / ICCD Italian Cultural Heritage Knowledge Graph",
                "ref": uid,
                "url": subj,
                "licence": "CC BY-SA 4.0 (ArCo / ICCD, Zenodo 3242580)",
            }
            body = {
                "id": rid,
                "kind": "arco_iccd",
                "kind_label": "Italian ICCD ArCo heritage record",
                "title": title[:400],
                "artist": slot.get("creator", "")[:250],
                "source": source_obj,
                "fields": fields,
                "numbers": [],
            }
            facts.append(
                NodeFact(
                    node_id=f"provrec:{rid}",
                    subtype="provenance_record",
                    attrs={
                        "record_id": rid,
                        "kind": "arco_iccd",
                        "kind_label": "Italian ICCD ArCo heritage record",
                        "title": title[:500],
                        "artist": slot.get("creator", "")[:300],
                        "source_name": source_obj["name"],
                        "source_ref": uid,
                        "source_url": subj,
                        "licence": source_obj["licence"],
                        "has_image": "false",
                        "picture_file": "",
                        "body_json": json.dumps(body, ensure_ascii=False),
                        "numbers_json": "[]",
                    },
                    source_record_id={"record_id": rid},
                    source_revision={"v": "arco_v1"},
                )
            )
            if len(facts) >= self.max_records:
                break
        return SourceRun(facts=facts)
