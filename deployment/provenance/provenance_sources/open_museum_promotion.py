"""Promote NGA, Mia, Smithsonian, and Yale LUX open-data records into standard
``museum_painting`` + ``ownership_event`` readings so they participate in Verso's
``ownership-history``, ``dealer-lead``, ``loss-lead``, and ``owner_index`` pipelines.

Unlike ``museum_open_data.py`` (which keeps raw verbatim records across all media),
this module selects pre-1946 paintings with clean date/dimension/provenance parsing
matching ``museum_records.py``'s ``Reading = (attrs, events)`` contract.
No database and no network.
"""
from __future__ import annotations

import collections
import json
import re
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional

from . import museum_open_data as mod
from . import museum_records as mr

Reading = mr.Reading

_PAINTING_RE = re.compile(
    r"\b(?:painting|paintings|oil\s+on|tempera\s+on|acrylic\s+on|panel\s+painting|"
    r"easel\s+painting|altarpiece|gouache|watercolor|watercolour|pastel|fresco)\b",
    re.I,
)
_EXCLUDE_MEDIA_RE = re.compile(
    r"\b(?:photograph|gelatin\s+silver|engraving|etching|lithograph|woodcut|print\b|"
    r"sculpture|ceramic|porcelain|textile|furniture|coin|medal|book|manuscript)\b",
    re.I,
)

_CM_PAIR = re.compile(
    r"(?P<h>\d+(?:[.,]\d+)?)\s*(?:cm)?\s*[×xX]\s*(?P<w>\d+(?:[.,]\d+)?)\s*(?P<u>cm|mm|in\.?|inches|m\b)",
    re.I,
)
_YEAR_RE = re.compile(r"\b(1[0-9]{3}|20[0-2][0-9])\b")
_DEALER_HINT = re.compile(
    r"\b(?:galerie|gallery|art\s+dealer|kunsthandlung|kunsthandel|knoedler|wildenstein|"
    r"duveen|durand-ruel|rosenberg|seligmann|bernheim|bohler|böhler|haberstock|lange|"
    r"weinmüller|lempertz|christie|sotheby|dorotheum|drouot|schaeff?er|acav|dealer|agent)\b",
    re.I,
)
_EVENT_TYPE_HINTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bequest", re.compile(r"\b(?:bequest|bequeathed)\b", re.I)),
    ("gift", re.compile(r"\b(?:gift|given|donated|presented)\b", re.I)),
    ("inheritance", re.compile(r"\b(?:descent|descended|inherited|estate\s+of|heir|widow|son|daughter)\b", re.I)),
    ("sale", re.compile(r"\b(?:sold|sale|auction|purchased|bought|acquired\s+from|with\s+.*gallery)\b", re.I)),
)
_PARTY_LEAD = re.compile(
    r"^(?:(?:purchased|bought|acquired|sold|gift|bequest|with|by\s+descent\s+to|estate\s+of|collection\s+of)\s+"
    r"(?:from|by|to|of|through|at)?\s*)?",
    re.I,
)


def _is_painting(*values: Optional[str]) -> bool:
    joined = " ".join(v for v in values if v).strip()
    if not joined:
        return False
    if _PAINTING_RE.search(joined):
        return True
    return False


def _latest_year(text: Optional[str]) -> Optional[int]:
    if not text:
        return None
    years = [int(y) for y in _YEAR_RE.findall(str(text))]
    return max(years) if years else None


def _parse_dimensions_cm(text: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    if not text:
        return None, None, None
    m = _CM_PAIR.search(text)
    if not m:
        return None, None, None
    h = float(m.group("h").replace(",", "."))
    w = float(m.group("w").replace(",", "."))
    unit = m.group("u").lower().rstrip(".")
    basis = mr.CM_STATED
    if unit == "mm":
        h, w, basis = h / 10.0, w / 10.0, mr.CONVERTED
    elif unit in ("in", "inches"):
        h, w, basis = h * 2.54, w * 2.54, mr.CONVERTED
    elif unit == "m":
        h, w, basis = h * 100.0, w * 100.0, mr.CONVERTED
    if not (mr.SMALLEST_STATED_CM <= h <= mr.LARGEST_CM and mr.SMALLEST_STATED_CM <= w <= mr.LARGEST_CM):
        return None, None, None
    return f"{round(h, 2):g}", f"{round(w, 2):g}", basis


def parse_english_provenance_steps(text: Optional[str]) -> list[dict[str, Any]]:
    """Split semicolon- or paragraph-delimited English museum provenance text into ownership steps."""
    if not text or not text.strip():
        return []
    # Split on semicolons outside parentheses or double newlines.
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in text.replace("\r\n", "\n"):
        if ch in "([":
            depth += 1
        elif ch in ")]" and depth > 0:
            depth -= 1
        if ch == ";" and depth == 0:
            piece = "".join(buf).strip()
            if piece:
                parts.append(piece)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)

    steps: list[dict[str, Any]] = []
    for seq, piece in enumerate(parts, start=1):
        clean = " ".join(piece.split()).strip(" .")
        if not clean:
            continue
        step = mr.read_step(seq, clean)
        body = mr.outside_asides(clean)
        etype = next((name for name, rx in _EVENT_TYPE_HINTS if rx.search(body)), None)
        if etype:
            step["event_type"] = etype
        # Extract leading party segment before first comma/date/bracket.
        lead = _PARTY_LEAD.sub("", body).strip()
        party = re.split(r"[,;\(\[]|\b(?:1[4-9]\d{2}|20[0-2]\d)\b", lead, maxsplit=1)[0].strip(" .:-")
        if party and len(party) >= 3 and any(c.isalpha() for c in party):
            step["party_name"] = party[:200]
            step["party_role"] = "dealer" if _DEALER_HINT.search(clean) else "owner"
        steps.append(step)
    return steps


def promote_nga_record(payload: Mapping[str, Any], counts: collections.Counter) -> Optional[Reading]:
    """Promote one NGA object payload into a ``museum_painting`` Reading, or None if not a painting."""
    counts["nga_promoted_read"] += 1
    classification = str(payload.get("classification") or "")
    sub = str(payload.get("subclassification") or "")
    medium = str(payload.get("medium") or "")
    if not _is_painting(classification, sub, medium):
        counts["nga_promoted_left_out_not_painting"] += 1
        return None
    if _EXCLUDE_MEDIA_RE.search(classification):
        counts["nga_promoted_left_out_not_painting"] += 1
        return None

    object_id = str(payload.get("objectid") or payload.get("record_id") or "").strip()
    if not object_id:
        counts["nga_promoted_left_out_no_id"] += 1
        return None

    artists: list[str] = []
    raw_const = payload.get("constituents")
    if isinstance(raw_const, str) and raw_const.strip():
        try:
            for item in json.loads(raw_const):
                role = str(item.get("role") or "").lower()
                person = item.get("constituent") or {}
                name = str(person.get("forwarddisplayname") or person.get("preferreddisplayname") or "").strip()
                if name and ("artist" in role or "painter" in role or not role):
                    if name not in artists:
                        artists.append(name)
        except ValueError:
            pass
    if not artists and payload.get("attribution"):
        artists = [str(payload["attribution"]).strip()]

    made = _latest_year(payload.get("endyear") or payload.get("displaydate"))
    acq = _latest_year(payload.get("accessionnum") or payload.get("creditline"))
    h_cm, w_cm, size_basis = _parse_dimensions_cm(payload.get("dimensions"))
    prov = payload.get("provenance_verbatim") or payload.get("provenancetext")
    prov_str = str(prov).strip() if prov else None
    attrs = {
        "object_id": object_id,
        "institution": "National Gallery of Art, Washington",
        "accession_number": payload.get("accessionnum") or None,
        "title": payload.get("title") or None,
        "artist_names": artists,
        "height_cm": h_cm,
        "width_cm": w_cm,
        "size_basis": size_basis,
        "dimensions": payload.get("dimensions") or None,
        "end_year": made,
        "made_verbatim": payload.get("displaydate") or None,
        "acquisition_year": acq,
        "acquisition_verbatim": payload.get("creditline") or None,
        "provenance_text": prov_str,
        "rights": payload.get("terms_note"),
    }
    return attrs, parse_english_provenance_steps(prov_str)


def promote_mia_record(payload: Mapping[str, Any], counts: collections.Counter) -> Optional[Reading]:
    """Promote one Mia object payload (own-folder copy only) into a ``museum_painting`` Reading."""
    counts["mia_promoted_read"] += 1
    if payload.get("copy_place") == "other_folder":
        counts["mia_promoted_left_out_duplicate_copy"] += 1
        return None
    classification = str(payload.get("classification") or "")
    obj_name = str(payload.get("object_name") or "")
    medium = str(payload.get("medium") or "")
    if not _is_painting(classification, obj_name, medium):
        counts["mia_promoted_left_out_not_painting"] += 1
        return None

    object_id = str(payload.get("object_id") or payload.get("record_id") or "").strip()
    if not object_id:
        counts["mia_promoted_left_out_no_id"] += 1
        return None

    artist = str(payload.get("artist") or "").strip()
    artists = [artist] if artist else []
    made = _latest_year(payload.get("dated"))
    acq = _latest_year(payload.get("creditline") or payload.get("accession_number"))
    h_cm, w_cm, size_basis = _parse_dimensions_cm(payload.get("dimension"))
    prov = payload.get("provenance_verbatim") or payload.get("provenance")
    prov_str = str(prov).strip() if prov else None
    attrs = {
        "object_id": object_id,
        "institution": "Minneapolis Institute of Art",
        "accession_number": payload.get("accession_number") or None,
        "title": payload.get("title") or None,
        "artist_names": artists,
        "height_cm": h_cm,
        "width_cm": w_cm,
        "size_basis": size_basis,
        "dimensions": payload.get("dimension") or None,
        "end_year": made,
        "made_verbatim": payload.get("dated") or None,
        "acquisition_year": acq,
        "acquisition_verbatim": payload.get("creditline") or None,
        "provenance_text": prov_str,
        "rights": payload.get("terms_note"),
    }
    return attrs, parse_english_provenance_steps(prov_str)


def promote_smithsonian_record(payload: Mapping[str, Any], counts: collections.Counter) -> Optional[Reading]:
    """Promote one Smithsonian open-access record into a ``museum_painting`` Reading."""
    counts["smithsonian_promoted_read"] += 1
    content_raw = payload.get("content")
    content: dict[str, Any] = {}
    if isinstance(content_raw, str) and content_raw.strip():
        try:
            content = json.loads(content_raw)
        except ValueError:
            content = {}
    elif isinstance(content_raw, Mapping):
        content = dict(content_raw)

    indexed = content.get("indexedStructured") or {}
    freetext = content.get("freetext") or {}
    obj_types = " ".join(str(x) for x in (indexed.get("object_type") or []))
    phys = " ".join(str(x.get("content") or "") for x in (freetext.get("physicalDescription") or []) if isinstance(x, Mapping))
    if not _is_painting(obj_types, phys):
        counts["smithsonian_promoted_left_out_not_painting"] += 1
        return None

    object_id = str(payload.get("record_id") or payload.get("id") or "").strip()
    if not object_id:
        counts["smithsonian_promoted_left_out_no_id"] += 1
        return None

    artists = [
        str(n.get("content")).strip()
        for n in (freetext.get("name") or [])
        if isinstance(n, Mapping) and n.get("content") and "artist" in str(n.get("label") or "").lower()
    ]
    dates = " ".join(str(d.get("content") or "") for d in (freetext.get("date") or []) if isinstance(d, Mapping))
    made = _latest_year(dates) or _latest_year(" ".join(str(x) for x in (indexed.get("date") or [])))
    credit = " ".join(str(c.get("content") or "") for c in (freetext.get("creditLine") or []) if isinstance(c, Mapping))
    acq = _latest_year(credit)
    h_cm, w_cm, size_basis = _parse_dimensions_cm(phys)
    prov_parts: list[str] = []
    if payload.get("provenance_verbatim"):
        prov_parts.append(str(payload["provenance_verbatim"]).strip())
    if payload.get("previous_owners_verbatim"):
        try:
            prev = json.loads(str(payload["previous_owners_verbatim"]))
            if isinstance(prev, list):
                prov_parts.extend(str(p).strip() for p in prev if str(p).strip())
        except ValueError:
            pass
    prov_str = "; ".join(prov_parts) or None
    unit = str(payload.get("unit") or payload.get("unitCode") or "smithsonian").upper()
    attrs = {
        "object_id": object_id,
        "institution": f"Smithsonian ({unit})",
        "accession_number": None,
        "title": payload.get("title") or None,
        "artist_names": artists,
        "height_cm": h_cm,
        "width_cm": w_cm,
        "size_basis": size_basis,
        "dimensions": phys or None,
        "end_year": made,
        "made_verbatim": dates or None,
        "acquisition_year": acq,
        "acquisition_verbatim": credit or None,
        "provenance_text": prov_str,
        "rights": payload.get("terms_note"),
    }
    return attrs, parse_english_provenance_steps(prov_str)


def promote_yale_record(payload: Mapping[str, Any], counts: collections.Counter) -> Optional[Reading]:
    """Promote one Yale LUX Linked Art payload into a ``museum_painting`` Reading."""
    counts["yale_promoted_read"] += 1
    classified = str(payload.get("classified_as") or "")
    made_of = str(payload.get("made_of") or "")
    if not _is_painting(classified, made_of):
        counts["yale_promoted_left_out_not_painting"] += 1
        return None

    object_id = str(payload.get("record_id") or "").strip()
    if not object_id:
        counts["yale_promoted_left_out_no_id"] += 1
        return None

    artists: list[str] = []
    raw_makers = payload.get("makers")
    if isinstance(raw_makers, str) and raw_makers.strip():
        try:
            for m in json.loads(raw_makers):
                for name in m.get("carried_out_by") or []:
                    s = str(name).strip()
                    if s and s not in artists:
                        artists.append(s)
        except ValueError:
            pass

    statements_text = ""
    made_verbatim = None
    dim_text = None
    raw_stmts = payload.get("statements")
    if isinstance(raw_stmts, str) and raw_stmts.strip():
        try:
            for st in json.loads(raw_stmts):
                labels = " ".join(st.get("classified_as") or []).lower()
                content = str(st.get("content") or "").strip()
                if not content:
                    continue
                if "date" in labels and not made_verbatim:
                    made_verbatim = content
                if "dimension" in labels and not dim_text:
                    dim_text = content
                statements_text += " " + content
        except ValueError:
            pass

    made = _latest_year(made_verbatim or statements_text)
    h_cm, w_cm, size_basis = _parse_dimensions_cm(dim_text)
    prov = payload.get("provenance_verbatim")
    prov_str = str(prov).strip() if prov else None
    attrs = {
        "object_id": object_id,
        "institution": "Yale University (LUX)",
        "accession_number": None,
        "title": payload.get("label") or None,
        "artist_names": artists,
        "height_cm": h_cm,
        "width_cm": w_cm,
        "size_basis": size_basis,
        "dimensions": dim_text,
        "end_year": made,
        "made_verbatim": made_verbatim,
        "acquisition_year": None,
        "acquisition_verbatim": None,
        "provenance_text": prov_str,
        "rights": payload.get("terms_note"),
    }
    return attrs, parse_english_provenance_steps(prov_str)


def iter_promoted_open_museums(root: Path, counts: collections.Counter) -> Iterator[tuple[str, Reading]]:
    """Yield ``(museum_slug, Reading)`` for any of NGA, Mia, Smithsonian, Yale LUX present on disk."""
    gh_note_p = root / mod.NOTES["github"]
    gh_note = mod.terms_note(gh_note_p.read_text(encoding="utf-8"), mod.NOTES["github"]) if gh_note_p.is_file() else ""

    if all((root / p).is_file() for p in (mod.NGA_PEOPLE, mod.NGA_LINKS, mod.NGA_OBJECTS)):
        for _ent, _fam, _title, _kind, payload in mod.nga_records(
            [(root / mod.NGA_PEOPLE).read_bytes()],
            [(root / mod.NGA_LINKS).read_bytes()],
            [(root / mod.NGA_OBJECTS).read_bytes()],
            gh_note,
            counts,
        ):
            reading = promote_nga_record(payload, counts)
            if reading is not None:
                yield "nga", reading

    if (root / mod.MIA_TAR).is_file():
        for _ent, _fam, _title, _kind, payload in mod.mia_records((root / mod.MIA_TAR).read_bytes(), gh_note, counts):
            reading = promote_mia_record(payload, counts)
            if reading is not None:
                yield "mia", reading

    sm_note_p = root / mod.NOTES["smithsonian"]
    if (root / mod.SMITHSONIAN).is_dir() and sm_note_p.is_file():
        sm_note = mod.terms_note(sm_note_p.read_text(encoding="utf-8"), mod.NOTES["smithsonian"])
        units = []
        for unit in mod.UNITS:
            idx_p = root / mod.SMITHSONIAN / unit / "index.txt"
            if not idx_p.is_file():
                continue
            held = [
                (p.name, p.read_bytes)
                for p in sorted((root / mod.SMITHSONIAN / unit).glob("*.txt"))
                if p.name != "index.txt"
            ]
            units.append((unit, idx_p.read_text(encoding="utf-8"), held))
        if units:
            for _ent, _fam, _title, _kind, payload in mod.smithsonian_records(units, sm_note, counts):
                reading = promote_smithsonian_record(payload, counts)
                if reading is not None:
                    yield "smithsonian", reading

    yale_note_p = root / mod.NOTES["yale"]
    if (root / mod.YALE_IDS).is_file() and (root / mod.YALE_OBJECTS).is_dir() and yale_note_p.is_file():
        yale_note = mod.terms_note(yale_note_p.read_text(encoding="utf-8"), mod.NOTES["yale"])
        import gzip

        objs = [
            (f"{mod.YALE_OBJECTS}/{p.name}", gzip.decompress(p.read_bytes()))
            for p in sorted((root / mod.YALE_OBJECTS).glob("*.json.gz"))
        ]
        for _ent, _fam, _title, _kind, payload in mod.yale_records(
            (root / mod.YALE_IDS).read_text(encoding="utf-8"), objs, yale_note, counts
        ):
            reading = promote_yale_record(payload, counts)
            if reading is not None:
                yield "yale", reading
