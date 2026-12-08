"""Read the Dutch WO2 portal's official bulk feed into records and ownership timelines.

The portal joins the Dutch national collection (NK), the declarations of the Stichting Nederlandsch
Kunstbezit (SNK) and related lists. A timeline step is the portal's reconstruction, and it keeps the
archive reference the portal gives. A record says what the portal holds, not who owned a work.

The portal states no terms on reuse, and its records hold no rights field. Every row says so. Its
rate limit reply names this feed as the route for bulk access.

Left out and counted: thumbnail links (no image is fetched here) and the portal's free-text research
notes, which can restate the conclusions of restitution decisions. A timeline row that points to a
restitution case keeps the case's name, date and link, and no text from it.

Standard library only: no database, no network and no model.
"""
from __future__ import annotations

import collections
import gzip
import re
import xml.etree.ElementTree as ET
from typing import Any, Iterable, Iterator, Optional

PATTERN = "dutch-portal-1"
FEED = "https://wo2.collectienederland.nl/api/oai-pmh"
FEED_FOLDER = "records/nk_wo2/oai_edm"
TERMS_LABEL = "The portal states no terms on reuse. Official bulk feed; the records hold no rights field."
TEXT_LIMIT = 1000
_OAI = "{http://www.openarchives.org/OAI/2.0/}"
_RDF_ABOUT = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about"
_RDF_RESOURCE = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}resource"
_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
#: A creator name that names nobody.
_NOBODY = {"onbekend", "anoniem", "unknown", "anonymous"}
_CM = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*cm\s*$")


def _tag(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _text(element: Optional[ET.Element]) -> Optional[str]:
    if element is None or element.text is None:
        return None
    return " ".join(element.text.split()) or None


def _dutch_first(parent: ET.Element, name: str) -> Optional[str]:
    """A field's Dutch text, the source's own words, or the first text it has."""
    found = [child for child in parent if _tag(child) == name]
    for child in found:
        if child.get(_LANG) == "nl" and _text(child):
            return _text(child)
    for child in found:
        if _text(child):
            return _text(child)
    return None


def _all(parent: ET.Element, name: str) -> list[str]:
    out: list[str] = []
    for child in parent:
        if _tag(child) == name:
            text = _text(child)
            if text and text not in out:
                out.append(text)
    return out


def _centimetres(text: Optional[str]) -> Optional[str]:
    """A size in centimetres, as the digits say. Any other unit stays blank."""
    match = _CM.match(text or "")
    return match.group(1).replace(",", ".") if match else None


def _cho(rdf: ET.Element, nk_record: Optional[ET.Element], counts: collections.Counter) -> Optional[ET.Element]:
    """The object the record names. A record can carry objects it only refers to."""
    objects = [child for child in rdf if _tag(child) == "CHO"]
    wanted = None
    if nk_record is not None:
        for child in nk_record:
            if _tag(child) == "cho":
                wanted = child.get(_RDF_RESOURCE)
    for child in objects:
        if wanted and child.get(_RDF_ABOUT) == wanted:
            return child
    if len(objects) > 1:
        counts["portal_several_objects_first_taken"] += 1
    return objects[0] if objects else None


def _creators(cho: Optional[ET.Element]) -> tuple[list[str], list[str]]:
    names: list[str] = []
    roles: list[str] = []
    if cho is None:
        return names, roles
    for holder in cho:
        if _tag(holder) != "creator":
            continue
        for node in holder.iter():
            if _tag(node) in ("Creator", "Description"):
                name = _dutch_first(node, "creatorName")
                if name and name.casefold() not in _NOBODY and name not in names:
                    names.append(name)
                role = _dutch_first(node, "creationRole")
                if role and role not in roles:
                    roles.append(role)
    return names, roles


def _size(cho: Optional[ET.Element]) -> dict[str, Optional[str]]:
    height = width = verbatim = None
    if cho is not None:
        for holder in cho:
            if _tag(holder) != "dimension":
                continue
            for node in holder.iter():
                if _tag(node) == "Dimension":
                    high, wide = _dutch_first(node, "heightLength"), _dutch_first(node, "width")
                    verbatim = verbatim or " x ".join(x for x in (high, wide) if x) or None
                    height = height or _centimetres(high)
                    width = width or _centimetres(wide)
    return {"height_cm": height, "width_cm": width, "size_verbatim": verbatim}


def _declarations(rdf: ET.Element) -> list[dict[str, Optional[str]]]:
    out = []
    for child in rdf:
        if _tag(child) == "SNKDeclaration":
            row = {key: _dutch_first(child, field) for key, field in (
                ("number", "snkNumber"), ("status", "snkStatus"), ("name", "snkName"), ("place", "snkPlace"),
                ("date", "snkDate"), ("source", "snkSource"))}
            if any(row.values()):
                out.append(row)
    return out


def read_step(entry: ET.Element, position: int) -> dict[str, Any]:
    """One timeline row, with the archive reference the portal gives it. A row about a restitution
    case keeps no notes, so no text from a decision comes in."""
    kind = _text(next((c for c in entry if _tag(c) == "timeline_type"), None))
    return {
        "step_no": str(position), "sort_order": _text(next((c for c in entry if _tag(c) == "timeline_sort_order"), None)),
        "step_type": kind,
        "header": _dutch_first(entry, "timeline_header"), "party_verbatim": _dutch_first(entry, "timeline_owner"),
        "role": _dutch_first(entry, "timeline_role"), "place": _dutch_first(entry, "timeline_location"),
        "value_verbatim": _dutch_first(entry, "timeline_value"), "date_verbatim": _dutch_first(entry, "timeline_date"),
        "start_verbatim": _dutch_first(entry, "timeline_start_date"), "end_verbatim": _dutch_first(entry, "timeline_end_date"),
        "archive_source": _dutch_first(entry, "timeline_source"), "link": _text(next((c for c in entry if _tag(c) == "timeline_link"), None)),
        "notes_verbatim": None if kind == "restitutionCase" else (_dutch_first(entry, "timeline_notes") or "")[:TEXT_LIMIT] or None}


def read_record(record: ET.Element, counts: collections.Counter) -> Optional[tuple[dict[str, Any], list[dict[str, Any]]]]:
    """(the record, its steps in the portal's order), or None for a deleted or empty row."""
    header = record.find(_OAI + "header")
    metadata = record.find(_OAI + "metadata")
    if header is None or header.get("status") == "deleted" or metadata is None or not len(metadata):
        counts["portal_rows_deleted_or_empty"] += 1
        return None
    rdf = metadata[0]
    identifier = _text(header.find(_OAI + "identifier"))
    if identifier is None:
        counts["portal_rows_no_identifier"] += 1
        return None
    nk_record = next((child for child in rdf if _tag(child) == "NKRecord"), None)
    cho = _cho(rdf, nk_record, counts)
    if cho is None:
        counts["portal_records_no_object"] += 1
    names, roles = _creators(cho)
    title = (_dutch_first(cho, "title") if cho is not None else None) or None
    declarations = _declarations(rdf)
    counts["portal_research_notes_left_out"] += sum(1 for child in rdf if _tag(child) == "ResearchInformation")
    steps = [read_step(entry, i) for i, entry in enumerate(child for child in rdf if _tag(child) == "TimelineEntry")]
    steps.sort(key=lambda s: (int(s["sort_order"]) if (s["sort_order"] or "").isdigit() else 10**6, int(s["step_no"])))
    payload: dict[str, Any] = {
        "record_id": identifier, "set_name": _text(header.find(_OAI + "setSpec")),
        "collection": _dutch_first(nk_record, "collectionType") if nk_record is not None else None,
        "record_uri": nk_record.get(_RDF_ABOUT) if nk_record is not None else None,
        "object_uri": cho.get(_RDF_ABOUT) if cho is not None else None,
        "object_number": _dutch_first(cho, "objectNumber") if cho is not None else None,
        "title": None if title in (None, "-") else title,
        "description_verbatim": ((_dutch_first(cho, "description") or "")[:TEXT_LIMIT] or None) if cho is not None else None,
        "creator_names": names, "creator_roles": roles,
        "object_name": _dutch_first(cho, "objectName") if cho is not None else None,
        "material": _all(cho, "material") if cho is not None else [],
        "restitution_state": _dutch_first(nk_record, "currentRestitutionState") if nk_record is not None else None,
        "declarations": declarations, "datestamp": _text(header.find(_OAI + "datestamp")),
        "feed": FEED, "terms": TERMS_LABEL, "pattern": PATTERN, **_size(cho)}
    return payload, steps


def read_pages(pages: Iterable[bytes], counts: collections.Counter) -> Iterator[tuple[dict[str, Any], list[dict[str, Any]]]]:
    """Each record of the saved feed pages. A record seen twice is counted and read once."""
    seen: set[str] = set()
    for data in pages:
        root = ET.fromstring(gzip.decompress(data))
        counts["portal_pages_read"] += 1
        for record in root.iter(_OAI + "record"):
            counts["portal_rows_read"] += 1
            found = read_record(record, counts)
            if found is None:
                continue
            if found[0]["record_id"] in seen:
                counts["portal_rows_repeated"] += 1
                continue
            seen.add(found[0]["record_id"])
            yield found
