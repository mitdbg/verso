"""Read Getty's "D" sale catalogues, 1930 to 1945, from the parsed file. No database and no network.

The file holds three kinds of row. A ``sale_event`` is one catalogue and a ``sale_lot`` is one lot in
it; each becomes a record. A ``provenance_event`` only restates a lot as an auction offer, so it is
left out and counted by name. Nothing else is expected, so any other row stops the run.

Lots come first and each sale comes after them, because a sale's number of lots is known only at the
end of the file. Getty entered lots for only some sales. A sale with none says so.

Getty's repeated lots keep the file's key: ``D-1708:0031~3c2008ae``. Each is its own record.

The file is large and a run holds every version in memory, so columns nothing reads are not kept:
see ``kept``.
"""
from __future__ import annotations

import collections
import json
import re
from typing import Any, Iterable, Iterator, Mapping, Optional

SALE = "sale"
LOT = "sale_lot"
#: Columns neither the export nor a check reads. Identity keys and normalised date bounds are dropped by name in ``kept``.
UNREAD = {"lot_notes", "artist_info", "hand_notes", "normalised_by"}


class SalesError(ValueError):
    """A sales file that cannot be read as this module expects."""


def kept(attrs: Mapping[str, Any]) -> dict[str, Any]:
    """A row's attributes without the columns nothing reads."""
    return {k: v for k, v in attrs.items() if k not in UNREAD and not k.endswith("_identity_keys") and "_earliest_" not in k and "_latest_" not in k}


def lines_of(chunks: Iterable[bytes]) -> Iterator[Mapping[str, Any]]:
    """The JSON rows of a file that arrives in pieces."""
    rest = b""
    for chunk in chunks:
        parts = (rest + chunk).split(b"\n")
        rest = parts.pop()
        for part in parts:
            if part.strip():
                yield json.loads(part)
    if rest.strip():
        yield json.loads(rest)


def read_sales(chunks: Iterable[bytes], counts: collections.Counter) -> Iterator[tuple[str, dict[str, Any]]]:
    """(``sale_lot``, its attributes) for each lot, then (``sale``, its attributes) for each sale.

    Every row is counted, as used or left out by name, under ``sale_file_rows``. The attributes gain
    ``key``, and a sale gains ``lots_in_getty_data``."""
    sales: dict[str, dict[str, Any]] = {}
    lots: collections.Counter = collections.Counter()
    seen: set[str] = set()
    for row in lines_of(chunks):
        counts["sale_file_rows"] += 1
        subtype, attrs = row.get("subtype"), row.get("attrs") or {}
        if subtype == "sale_lot":
            key = str(row["key"])
            if key in seen:
                raise SalesError(f"a lot key appears twice: {key}")
            seen.add(key)
            counts["sale_lots_used"] += 1
            counts["sale_lots_repeated_key"] += 1 if "~" in key else 0
            lots[str(attrs["catalog_number"])] += 1
            yield LOT, {**kept(attrs), "key": key}
        elif subtype == "sale_event":
            key = str(row["key"])
            if key in sales:
                raise SalesError(f"a sale appears twice: {key}")
            sales[key] = kept(attrs)
            counts["sale_events_used"] += 1
        elif subtype == "provenance_event":
            counts[f"sale_{attrs.get('event_type')}_events_left_out"] += 1
        else:
            raise SalesError(f"a row of unknown kind in the sales file: {subtype!r}")
    orphans = set(lots) - set(sales)
    if orphans:
        raise SalesError(f"lots of a sale the file does not hold: {sorted(orphans)[:5]}")
    for key, attrs in sales.items():
        counts["sales_without_lots"] += 0 if lots[key] else 1
        yield SALE, {**attrs, "key": key, "lots_in_getty_data": lots[key]}


def date_text(year: Any, month: Any = None, day: Any = None) -> Optional[str]:
    """A date as far as it is stated: ``1930``, ``1930-11`` or ``1930-11-12``. A month or day of 0 is
    Getty saying it is not stated, so it is left off."""
    def stated(part: Any) -> bool:
        return str(part or "").isdigit() and int(str(part)) > 0
    if not stated(year):
        return None
    out = str(year)
    if stated(month):
        out += f"-{int(str(month)):02d}"
        if stated(day):
            out += f"-{int(str(day)):02d}"
    return out


def first_day(attrs: Mapping[str, Any]) -> Optional[str]:
    return date_text(attrs.get("begin_date_year"), attrs.get("begin_date_month"), attrs.get("begin_date_day"))


def last_day(attrs: Mapping[str, Any]) -> Optional[str]:
    return date_text(attrs.get("end_date_year"), attrs.get("end_date_month"), attrs.get("end_date_day"))


def lot_day(attrs: Mapping[str, Any]) -> Optional[str]:
    return date_text(attrs.get("lot_date_year"), attrs.get("lot_date_month"), attrs.get("lot_date_day"))


def houses(attrs: Mapping[str, Any]) -> str:
    return "; ".join(str(name) for name in attrs.get("auction_house_names") or [])


def sale_title(attrs: Mapping[str, Any]) -> str:
    """The auction house, the city, the first day and the catalogue number. Two sales can share the first three."""
    return ", ".join(part for part in (houses(attrs), attrs.get("city"), first_day(attrs), attrs["key"]) if part)


#: Words of a street ending in one of these and followed by a house number. "ring" is not here: Hering and Göring end in it.
_SUFFIX = r"(?:stra(?:ß|ss)e|str\.?|gasse|platz|allee|weg|damm|markt|ufer|zeile|kai|quai)"
_STEM = r"(?:[A-ZÄÖÜ][\w.\-]*|\.{2,}\s?\w*)"
_STREETS = ("(?:" + _STEM + _SUFFIX + r"\.?"
            r"|[A-ZÄÖÜ][\w.\-]*-(?:Stra(?:ß|ss)e|Platz|Gasse)"
            r"|[A-ZÄÖÜ][\w.\-]*\s(?:Stra(?:ß|ss)e|Str\.|Allee)"
            r"|(?:Kärntner|Schotten|Park|Schubert|Stuben|Burg|Arenberg|Opern|Kolowrat|Franzens)ring"
            r"|[A-ZÄÖÜ][\w.\-]*-Ring"
            r"|Am Südpark|Freyung|Hohe Warte|Hoher Markt|Neuer Markt|Linke Wienzeile|Rechte Wienzeile|Kohlmarkt)")
_HOUSE = r"(?:\s*\[\s*\?\s*\])?(?:\s*(?:Nr\.?|Nº))?\s*\d+[a-z]?\b(?:\s*(?:u\.|und|-|/)\s*(?:\d+[a-z]?|[IVX]+)\b)*|\s+[ivx]+\b"
#: Words that belong to a street's name and stand before it. A surname before a street is kept, so a general word is not here.
_BEFORE = r"(?:(?:Prinz[\s-]Eugen|Prinz|Franz|Hermann|Dr\.|W\.|Von der|Hietzinger|Döblinger|Wiedner|Mariahilfer|Luxemburger|Landstraße)\s+)?"
#: A collection or a firm can be named after a street: "Sammlung Vieweg 12" is no address.
_NOT_AFTER = r"(?<!Sammlung )(?<!Galerie )(?<!Kunsthandlung )(?<!Kunstsalon )(?<!Besitz )(?<!Nachlaß )(?<!Museum )(?<!Kabinett )(?<!Haus )"
_STREET = re.compile(_NOT_AFTER + _BEFORE + _STREETS + r"(?:" + _HOUSE + r"|(?<=str\.)(?=\s*(?:\[|$)))")
_LONE_RING = re.compile(r"(?<=, )Ring\s+\d+[a-z]?\b")
_PHONE = re.compile(r"[\s,;/(–-]*\b(?:Tel\.|Tel:|Tel(?=\s+[A-Z]?[\s-]?\d)|Telephon|Telefon|Fernruf|Fernsprecher)[.:\s]*(?:Nr\.?\s*)?(?:Fernamt\s+\w+\s*)?[A-Z]?[\s-]?\d[\d/\s-]*\)?")
#: What can follow a house number and is still the address: floor, stair, door, entrance, corner, tram stop.
_DETAIL = re.compile(r"[\s,.;/–-]*(?:\(?(?:[IVX]+|\d+)\.?\s*(?:Stock|\w*[Ss]tiege|Mezz\w*)\b\.?\)?|\(?(?:Stock|\w*[Ss]tiege)\b\)?|Tür\s*(?:Nr\.?\s*)?(?:\d+\w*|[IVX]+)\b\.?|\(?Mezz\w*\.?\)?|\(?Hochpart\w*\.?\)?|\(?Parterre\b\)?|ptr\.|links\b|rechts\b"
                     r"|und(?=\s+(?:Mezz|Hochp|Parterre|Tür|\d|[IVX]))|[IVX]+/\d+\b|[IVX]+\b(?=\s*(?:\[|$))"
                     r"|\(?(?:Eingang|Ecke)\s[^,)]*\)?|\(Haltestelle[^)]*\)|\(?(?:im\s)?[\w-]+-Haus\b\)?|\([^()]*(?:ring|gasse|stra(?:ß|ss)e|platz)\s*\d+[^()]*\)|\[\s*\?\s*\])", re.I)
_DISTRICT = re.compile(r"(Wien)(?:,?\s*[IVX]{1,5}\.?(?:/\d+)?(?:\s*Bezirk)?)$|(Berlin)\s+[NSWOC]{1,2}(?:\s*\d+)?$")


def without_address(text: str) -> Optional[str]:
    """A seller or buyer as Getty wrote it, without a street address or telephone number.

    Only the address and telephone are removed; anything else stays, word for word. A string with neither
    comes back unchanged. None means nothing but an address was left."""
    rest = _PHONE.sub("", text)
    found = rest != text
    while (match := _STREET.search(rest) or _LONE_RING.search(rest)) is not None:
        found = True
        tail = rest[match.end():]
        while (more := _DETAIL.match(tail)) is not None:
            tail = tail[more.end():]
        head = _tidy(rest[:match.start()])
        tail = tail.lstrip(" ,.;/–-")
        rest = head + (tail if tail.startswith(")") or not head or not tail else f" {tail}" if tail.startswith("(") else f", {tail}")
    if not found:
        return text
    rest = _tidy(rest)
    return rest if re.search(r"[^\W\d_]{2}", rest) else None


def _tidy(text: str) -> str:
    """The end of what stands before an address: no separator, Vienna district or Berlin postal district."""
    text = text.rstrip(" ,;/–-(")
    return _DISTRICT.sub(lambda m: m.group(1) or m.group(2), text)
