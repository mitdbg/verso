"""Turn read collecting-point property cards into Mosaic records.

Input: one card as produced by the pilot (``nara_catalog.card_row`` plus the
fields a reader got from the front and back, each ``{"original", "confidence"}``).

Output: plain record dictionaries in the shapes of the Mosaic design
(``pact/changes/mosaic-deployment/designs/mosaic-deployment.md`` 3.1-3.3):

* ``property_card``: the card itself, with every field's original text, its
  normalised value, the rule that produced it, the reader and the reader's
  confidence; ``transcription_basis`` says the text is machine-read;
* ``artwork``: the object the card describes (title, artist, classification,
  dimensions, material), keyed by the Munich number;
* ``source_document``: one per scanned side, with its public image URL (the
  image itself is not stored);
* ``person`` / ``organisation``: the artist, the presumed owner and the
  depot possessor, each with the card's verbatim name; no identity key is
  invented (resolution is a separate track);
* ``provenance_event``: arrival at the collecting point, the exit (release,
  transfer or restitution) and, where the history line states it, a
  seizure; each with interval dates (earliest/latest start and end, whole
  days) and a date qualifier.

Edges are returned as ``(source_id, edge_type, target_id, attributes)``.

Nothing here reads the network or the disk.
"""

from __future__ import annotations

import calendar
import hashlib
import re
import unicodedata
from datetime import date
from typing import Any, Iterable

from mosaic_sources.nara_catalog import normalise_classification, parse_munich_number

SOURCE_KEY = "nara_m1946_cards"
DATE_RULE = "ccp-date-1"
DIMS_RULE = "ccp-dims-1"
EXIT_RULE = "ccp-exit-1"
ACTOR_RULE = "ccp-actor-kind-1"

# Countries and capitals that, as an exit destination, mean the object left
# Germany for a claimant nation (restitution). German destinations
# ("Ministerpräsident", "Bavarian State", "Germany") are releases.
_FOREIGN = {
    "france": "France", "paris": "France", "holland": "Netherlands", "netherlands": "Netherlands",
    "the hague": "Netherlands", "belgium": "Belgium", "brussels": "Belgium", "austria": "Austria",
    # "Linz" is deliberately absent: an exit "to Linz" went to the Führermuseum
    # project or its depots, not back to an Austrian owner.
    "vienna": "Austria", "wien": "Austria", "salzburg": "Austria",
    "czechoslovakia": "Czechoslovakia", "prague": "Czechoslovakia", "prag": "Czechoslovakia",
    "poland": "Poland", "warsaw": "Poland", "italy": "Italy", "rome": "Italy", "florence": "Italy",
    "hungary": "Hungary", "budapest": "Hungary", "yugoslavia": "Yugoslavia", "belgrade": "Yugoslavia",
    "greece": "Greece", "athens": "Greece", "ussr": "USSR", "russia": "USSR", "norway": "Norway",
    "oslo": "Norway", "luxembourg": "Luxembourg", "denmark": "Denmark", "usa": "USA",
    "united states": "USA", "great britain": "United Kingdom", "england": "United Kingdom",
}
_ORG_WORDS = re.compile(
    r"\b(museum|museums|galerie|gallery|gal\.|sammlung|collection|kunsthandlung|kunsthaus|bank|"
    r"church|kirche|kloster|abbey|stift|library|bibliothek|archiv|state|staat|government|regierung|"
    r"ministerium|ministry|ministerpr\w*|city|stadt|university|universit\w*|reich|nsdap|err|"
    r"einsatzstab|foundation|stiftung|verein|& co|co\.|gmbh|ag|firma|company|family|familie)\b", re.I)
_COUNTRIES = set(_FOREIGN.values()) | {"Germany", "Bavaria"}


def _slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:60] or hashlib.sha1(text.encode()).hexdigest()[:12]


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    t = re.sub(r"\s+", " ", text).strip(" .,;:-—_")
    return t or None


def _field(original: str | None, value: Any, rule: str, confidence: float | None, source: str) -> dict[str, Any]:
    return {"original": original, "value": value, "rule": rule, "confidence": confidence, "source": source}


# --------------------------------------------------------------------- dates

_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10,
          "xi": 11, "xii": 12}
_MONTHS = {"jan": 1, "januar": 1, "january": 1, "feb": 2, "februar": 2, "february": 2, "märz": 3, "maerz": 3,
           "march": 3, "mar": 3, "april": 4, "apr": 4, "mai": 5, "may": 5, "juni": 6, "june": 6, "jun": 6,
           "juli": 7, "july": 7, "jul": 7, "aug": 8, "august": 8, "sept": 9, "sep": 9, "september": 9,
           "okt": 10, "oct": 10, "oktober": 10, "october": 10, "nov": 11, "november": 11, "dez": 12,
           "dec": 12, "dezember": 12, "december": 12}
_MONTH_TOKEN = r"(\d{1,2}|[IVXivx]{1,4}|[A-Za-zä]{3,9})"
# day (or day range "12/13") . month (digits, Roman numeral or name) . year
_DMY = re.compile(r"(?<![\d/])(\d{1,2})(?:\s*/\s*(\d{1,2}))?\s*\.\s*" + _MONTH_TOKEN + r"\s*[.]?\s*(\d{4}|\d{2})(?!\d)")
# "10 JUNI 1949": a named or Roman month needs no dot after the day
_DMY_NAMED = re.compile(r"(?<![\d/])(\d{1,2})\s*\.?\s+([IVXivx]{1,4}|[A-Za-zä]{3,9})\s*\.?\s*(\d{4}|\d{2})(?!\d)")
_SLASH = re.compile(r"(?<![\d/.])(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4}|\d{2})(?![\d/])")
_MY = re.compile(r"(?<![\d.])(\d{1,2})\s*[./]\s*(\d{2}|19\d{2})(?![\d./])")
_Y = re.compile(r"(?<!\d)(19[0-9]{2})(?!\d)")


def _year(y: str) -> int:
    n = int(y)
    return 1900 + n if n < 100 else n


def _month(tok: str) -> int | None:
    t = tok.strip().lower()
    if t.isdigit():
        return int(t) if 1 <= int(t) <= 12 else None
    return _ROMAN.get(t) or _MONTHS.get(t)


def _span(text: str, first: date, last: date, qualifier: str, rule: str) -> dict[str, Any]:
    return {"text": text, "earliest": first.isoformat(), "latest": last.isoformat(),
            "qualifier": qualifier, "rule": rule}


def parse_date(text: str | None) -> dict[str, Any] | None:
    """Card dates as whole-day intervals.

    * ``15.7.45``, ``15.X.45``, ``25. IV. 1946``, ``10. Juni 1949``: day.month.year,
      month as digits, Roman numeral or German/English name (rule ``ccp-date-1``);
    * ``12/13.5.42``: a day range, earliest the first day, latest the second;
    * slash dates (``6/10/47``) are US-style month/day only when the second
      number cannot be a month; when both readings are possible the interval
      spans both and the qualifier is ``between`` (rule ``:ambiguous-dm-md``);
    * a month and year (``7.45``) or a bare year give that month or year.

    Impossible days (31.2.46) are refused, not adjusted. None when nothing is
    recognised.
    """
    if not text:
        return None
    m = _DMY.search(text)
    if m:
        mo = _month(m.group(3))
        if mo is not None:
            y = _year(m.group(4))
            try:
                first = date(y, mo, int(m.group(1)))
                last = date(y, mo, int(m.group(2))) if m.group(2) else first
            except ValueError:
                return None
            if last < first:
                return None
            if m.group(2):
                return _span(m.group(0), first, last, "between", DATE_RULE + ":day-range")
            return _span(m.group(0), first, last, "exact", DATE_RULE)
    m = _DMY_NAMED.search(text)
    if m and _month(m.group(2)) is not None:
        try:
            d = date(_year(m.group(3)), _month(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
        return _span(m.group(0), d, d, "exact", DATE_RULE)
    m = _SLASH.search(text)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), _year(m.group(3))
        try:
            if a > 12 >= b:
                d = date(y, b, a)
                return _span(m.group(0), d, d, "exact", DATE_RULE + ":slash-dm")
            if b > 12 >= a:
                d = date(y, a, b)
                return _span(m.group(0), d, d, "exact", DATE_RULE + ":us-md")
            dm, md = date(y, b, a), date(y, a, b)
        except ValueError:
            return None
        if dm == md:
            return _span(m.group(0), dm, dm, "exact", DATE_RULE + ":slash")
        return _span(m.group(0), min(dm, md), max(dm, md), "between", DATE_RULE + ":ambiguous-dm-md")
    m = _MY.search(text)
    if m and 1 <= int(m.group(1)) <= 12:
        mo, y = int(m.group(1)), _year(m.group(2))
        if 1939 <= y <= 1960:
            last = calendar.monthrange(y, mo)[1]
            return {"text": m.group(0), "earliest": date(y, mo, 1).isoformat(),
                    "latest": date(y, mo, last).isoformat(), "qualifier": "between", "rule": DATE_RULE + ":month"}
    m = _Y.search(text)
    if m:
        y = int(m.group(1))
        return {"text": m.group(0), "earliest": f"{y}-01-01", "latest": f"{y}-12-31",
                "qualifier": "between", "rule": DATE_RULE + ":year"}
    return None


# --------------------------------------------------------------- dimensions

_NUM = r"(\d+(?:[.,]\d+)?)"
_DIMS = re.compile(_NUM + r"\s*[x×X]\s*" + _NUM + r"(?:\s*[x×X]\s*" + _NUM + r")?\s*(cm|mm|m)?\b")


def parse_dimensions(text: str | None) -> dict[str, Any] | None:
    """"118 x 236 cm" -> numbers in cm, in the order written.

    The card's printed L / W / H columns are not used consistently, so the
    order is kept as written and called ``dim_1_cm`` .. ``dim_3_cm``; the
    matcher compares them as an unordered set. A missing unit is taken as cm
    and the basis says so.
    """
    if not text:
        return None
    m = _DIMS.search(text)
    if not m:
        return None
    unit = m.group(4)
    factor = {"cm": 1.0, "mm": 0.1, "m": 100.0, None: 1.0}[unit]
    dims = [round(float(g.replace(",", ".")) * factor, 2) for g in m.groups()[:3] if g]
    out: dict[str, Any] = {"text": m.group(0), "rule": DIMS_RULE,
                           "basis": "order as written" + ("" if unit else "; unit not written, cm assumed")}
    for i, d in enumerate(dims, 1):
        out[f"dim_{i}_cm"] = d
    return out


# ---------------------------------------------------------------- actors

def actor_kind(name: str) -> str:
    if _ORG_WORDS.search(name):
        return "organisation"
    if name.strip().title() in _COUNTRIES or name.strip().lower() in _FOREIGN:
        return "organisation"
    return "person"


def _actor(name_verbatim: str, role: str, card_id: str, confidence: float | None, source: str) -> dict[str, Any]:
    name = _clean(name_verbatim) or name_verbatim
    kind = actor_kind(name)
    return {
        # One party record per card and role: names are not merged across cards here;
        # people resolution (design 5.5) decides which records are the same party.
        "id": f"mosaic:nara:{kind}:{card_id.rsplit(':', 1)[1]}-{role}-{_slug(name)}",
        "subtype": kind,
        "attributes": {"name": name, "name_verbatim": name_verbatim, "kind_rule": ACTOR_RULE,
                       "identity_keys": [], "source": SOURCE_KEY},
        "_role": role, "_card": card_id, "_confidence": confidence, "_source": source,
    }


# ------------------------------------------------------------------- exit

_EXIT_TO = re.compile(r"\bto\s+(?P<dest>[A-Za-zÀ-ſ][\wÀ-ſ .,'()-]*)", re.I)


def parse_exit(text: str | None, series: str) -> dict[str, Any] | None:
    if not text:
        return None
    when = parse_date(text)
    m = _EXIT_TO.search(text)
    dest = _clean(m.group("dest")) if m else None
    if dest is None:
        tail = _clean(_DMY.sub("", text))
        dest = tail if tail and re.search(r"[A-Za-z]{3}", tail) else None
    country = None
    if dest:
        low = dest.lower()
        for key, c in _FOREIGN.items():
            if re.search(r"\b" + re.escape(key) + r"\b", low):
                country = c
                break
    if series == "munich_restitutions" or country is not None:
        kind, why = "restitution", ("series is restitutions" if country is None else f"destination in {country}")
    elif series == "munich_transfers":
        kind, why = "transfer", "series is transfers"
    elif dest and re.search(r"\blinz\b", dest, re.I):
        kind, why = "collecting_point_release", "destination Linz is not treated as a restitution to Austria"
    else:
        kind, why = "collecting_point_release", "destination not a claimant nation"
    return {"date": when, "destination": dest, "country": country, "event_type": kind,
            "rule": f"{EXIT_RULE}: {why}"}


_SEIZED = re.compile(r"\b(confiscated|seized|beschlagnahmt|sichergestellt|confs\.)\s*(?:by\s+(?P<by>[^,;.\n]+))?", re.I)

# ------------------------------------------------------------- owner box

OWNER_RULE = "ccp-owner-box-1"
# Stamps put on the card in 1949 when the object was handed over: they say
# where it went, not who owned it.
_DISPOSITION = re.compile(r"minist\w*pr\w*sident|ministerpres\w*|[üu]e?bernommen", re.I)
_IDENTIFIED = re.compile(r"^\s*id\s*\.?\s*acc\s*\.?\s*(?:to)?\b", re.I)
_CUSTODY = re.compile(r"^\s*under\s+custody\s+of\b", re.I)
_COUNTRY_LINE = {c.lower() for c in _COUNTRIES} | set(_FOREIGN) | {"holland", "ussr", "germany"}


def parse_owner_box(text: str | None) -> dict[str, Any]:
    """Split the Presumed Owner box into owner, country, basis and disposition.

    Every line is kept and classified (rule ``ccp-owner-box-1``):

    * ``disposition``: 1949 hand-over stamps ("Ministerpräsident",
      "übernommen") and a country line directly next to such a stamp
      ("Germany" above "Ministerpräsident");
    * ``country``: a line that is only a country ("France", "Holland");
    * ``basis``: how the owner was identified ("id.acc.to ERR-records") and
      the lines that continue it;
    * ``custody``: "Under custody of USFA";
    * ``owner``: everything else, joined in order ("Berlin" +
      "art-dealer Hans W.Lange" -> "Berlin art-dealer Hans W.Lange").
    """
    out: dict[str, Any] = {"owner": None, "country": None, "basis": None, "custody": None,
                           "disposition": None, "lines": [], "rule": OWNER_RULE}
    if not text:
        return out
    lines = [ln.strip() for ln in text.splitlines() if _clean(ln)]
    kinds: list[str] = []
    in_basis = False
    for i, ln in enumerate(lines):
        bare = _clean(ln).lower()
        if _DISPOSITION.search(ln):
            kind = "disposition"
            in_basis = False
        elif _IDENTIFIED.search(ln):
            kind, in_basis = "basis", True
        elif in_basis:
            kind = "basis"
        elif _CUSTODY.search(ln):
            kind = "custody"
        elif bare in _COUNTRY_LINE:
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            prv = lines[i - 1] if i else ""
            kind = "disposition" if (_DISPOSITION.search(nxt) or _DISPOSITION.search(prv)) else "country"
        else:
            kind = "owner"
        kinds.append(kind)
    # an owner line that starts with a country ("Germany Ministerpräsident" on one line) is handled above;
    # a country written on the owner's own line ("France Seligmann") stays part of the owner text.
    for kind in ("owner", "basis", "custody", "disposition"):
        part = [ln for ln, k in zip(lines, kinds) if k == kind]
        out[kind] = _clean(" ".join(part)) if part else None
    countries = [_clean(ln) for ln, k in zip(lines, kinds) if k == "country"]
    out["country"] = countries[0] if countries else None
    out["lines"] = [{"text": ln, "kind": k} for ln, k in zip(lines, kinds)]
    return out


# ------------------------------------------------------------ identifiers

ID_RULE = "ccp-identifiers-1"
_ID_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("linz_no", re.compile(r"\bLinz\s*(?:No\.?|Nr\.?)?\s*(\d{1,5})(?:\s?(?-i:[a-e])\b)?", re.I)),
    ("linz_no", re.compile(r"(?<![\d/])(\d{1,5})\s+Linz\b", re.I)),
    ("k_no", re.compile(r"\bK\s*\.?\s*(\d{2,5})\b")),
    ("hitler_no", re.compile(r"\bHitler\s+(?:Nr\.?\s*)?(\d{1,5})\b", re.I)),
    ("hitler_no", re.compile(r"(?<![\d/])(\d{1,5})\s*\(?\s*Hitler\b(?!\s+\d)", re.I)),
    ("err_code", re.compile(r"\b(DW|SEL|R|BOR|ERR\s*GEM|MA-B|Bal|St)\s*-?\s*(\d{1,5})\b")),
]


def parse_identifiers(*texts: str | None) -> list[dict[str, Any]]:
    """Linz, K-, Hitler and ERR numbers from the number line and Identifying Marks.

    "Linz 694", "3168 Linz", "Linz Nr. 1741" -> linz_no; "K 598" -> k_no;
    "Hitler 2345", "511 Hitler", "2125 (Hitler)" -> hitler_no ("2069 Hitler
    3731" gives 3731: a number after the word wins); "SEL 151", "DW 110" ->
    err_code. Each hit keeps the text it came from.
    """
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for text in texts:
        if not text:
            continue
        flat = re.sub(r"\s+", " ", text)
        for kind, pat in _ID_PATTERNS:
            for m in pat.finditer(flat):
                value = (m.group(1).replace(" ", "") + " " + m.group(2)) if kind == "err_code" else m.group(1)
                if (kind, value) in seen:
                    continue
                seen.add((kind, value))
                found.append({"kind": kind, "value": value, "text": m.group(0).strip(), "rule": ID_RULE})
    return found


# --------------------------------------------------------- history events

HISTORY_EVENT_RULE = "ccp-history-events-1"
_AUCTION = re.compile(
    r"\b(?:Verst\.?|Versteigerung|Versteigert|Auktion|Auction|Verst\.\s*Kat\.?)\s*(?:bei\s+)?"
    r"(?P<house>(?!(?:No|Nr|Kat|Tafel)\b)[A-ZÄÖÜ][\w.\-]*(?:[ ,]+(?!\d|(?:No|Nr|Kat|Tafel)\b)[A-ZÄÖÜ][\w.\-]*){0,2})?"
    r"[ ,]*(?:\([^)]*\)\s*)?(?P<date>\d{1,2}(?:\s*/\s*\d{1,2})?\s*\.\s*(?:\d{1,2}|[IVX]{1,4}|[A-Za-zä]{3,9})\s*\.?\s*\d{2,4})?",
)
_CONSIGNOR = re.compile(r"\bEinbringer\s*:?\s*(?P<name>[^,;\n]+?(?:,\s*[A-ZÄÖÜa-zäöü][^,;\n]*)?)(?=,|;|\n|$)")


def parse_history_events(history: str | None, condition: str | None) -> list[dict[str, Any]]:
    """Seizures and auction sales from the history box; consignors from the condition box."""
    events: list[dict[str, Any]] = []
    if history:
        flat = re.sub(r"\s+", " ", history)
        s = _SEIZED.search(flat)
        if s:
            events.append({"event_type": "seizure", "party_name": _clean(s.group("by")), "party_role": "seized by",
                           "date": parse_date(flat[s.start():s.start() + 80]), "text": s.group(0),
                           "rule": HISTORY_EVENT_RULE + ":seizure"})
        for a in _AUCTION.finditer(flat):
            if not (a.group("house") or a.group("date")):
                continue
            events.append({"event_type": "auction_offer", "outcome": "sold",
                           "party_name": _clean(a.group("house")), "party_role": "auction house",
                           "date": parse_date(a.group("date")) if a.group("date") else None,
                           "text": a.group(0).strip(), "rule": HISTORY_EVENT_RULE + ":auction"})
    for text in (history, condition):
        if not text:
            continue
        for c in _CONSIGNOR.finditer(re.sub(r"[ \t]+", " ", text)):
            events.append({"event_type": "consignment", "party_name": _clean(c.group("name")),
                           "party_role": "consignor (Einbringer)", "date": None,
                           "text": c.group(0).strip(), "rule": HISTORY_EVENT_RULE + ":einbringer"})
    return events


# ---------------------------------------------------------- artwork key

def artwork_key(card: dict[str, Any]) -> str:
    """The artwork a card describes.

    A Munich number often covers a whole shipment (2399 = 316 objects from
    Aussee 1743/n), so the key is the Munich number with its sub-number and
    depot number. Without a sub-number or depot number the Munich number may
    be a group, so the NARA id is the key (one artwork per card).
    """
    mun = card.get("munich_no")
    qualifiers = [card.get("munich_sub"), card.get("depot_name"), card.get("depot_no")]
    if mun and (card.get("munich_sub") or card.get("depot_no")):
        return "mosaic:nara:artwork:munich-" + _slug(" ".join(p for p in [mun, *qualifiers] if p))
    return f"mosaic:nara:artwork:naid-{card['naid']}"


def artwork_keys(cards: Iterable[dict[str, Any]]) -> dict[int, str]:
    """Artwork keys for a whole index, NARA id -> key.

    The same key on cards of *different* series is the same object carded
    twice (an accession card and its Linz or transfer card): kept. The same
    key on several cards of *one* series means the key does not identify an
    object (a range such as "40407 Degerndorf 31/8-40896 Scheyern 55" on 600
    cards): those cards fall back to their NARA ids.
    """
    cards = list(cards)
    per_series: dict[tuple[str, str], int] = {}
    for c in cards:
        k = (artwork_key(c), c["series"])
        per_series[k] = per_series.get(k, 0) + 1
    out: dict[int, str] = {}
    for c in cards:
        k = artwork_key(c)
        out[c["naid"]] = k if per_series[(k, c["series"])] == 1 else f"mosaic:nara:artwork:naid-{c['naid']}"
    return out


# ------------------------------------------------------------------- card

def _val(side: dict[str, Any], name: str) -> tuple[str | None, float | None]:
    f = (side or {}).get(name) or {}
    return f.get("original"), f.get("confidence")


def card_records(card: dict[str, Any]) -> tuple[list[dict[str, Any]], list[tuple[str, str, str, dict[str, Any]]]]:
    """Records and edges for one read card."""
    naid = card["naid"]
    series = card["series"]
    reader = card.get("reader", "unknown")
    front, back = card.get("front") or {}, card.get("back") or {}
    src_f, src_b = f"card-front:{reader}", f"card-back:{reader}"
    card_id = f"mosaic:nara:property_card:{naid}"
    records: list[dict[str, Any]] = []
    edges: list[tuple[str, str, str, dict[str, Any]]] = []

    attrs: dict[str, Any] = {
        "source": SOURCE_KEY, "nara_naid": naid, "series": series, "series_naid": card.get("series_naid"),
        "catalog_title": card.get("title_verbatim"), "transcription_basis": "machine", "reader": reader,
        "access": "open", "rights": "US federal record (public domain); images via NARA catalogue",
    }

    # Identifiers: the catalogue's card number (keyed by NARA's indexers) and the card's own Mun. line.
    attrs["munich_no"] = _field(card.get("card_number_verbatim"), card.get("munich_no"),
                                card.get("card_number_rule") or "munich-number-1", None, "nara-catalog-title")
    attrs["depot_no"] = _field(card.get("card_number_verbatim"),
                               {"depot": card.get("depot_name"), "number": card.get("depot_no")}
                               if card.get("depot_name") or card.get("depot_no") else None,
                               card.get("card_number_rule") or "munich-number-1", None, "nara-catalog-title")
    num_text, num_conf = _val(front, "card_number")
    if num_text:
        parsed = parse_munich_number(re.sub(r"^\s*Mun\.?\s*", "", _clean(num_text) or ""))
        attrs["munich_no_on_card"] = _field(num_text, parsed.get("munich_no"), parsed["card_number_rule"], num_conf, src_f)

    cls_text, cls_conf = _val(front, "classification")
    attrs["classification"] = _field(cls_text or card.get("classification_verbatim"),
                                     normalise_classification(cls_text or card.get("classification_verbatim") or "") or None,
                                     "classification-key-1", cls_conf, src_f if cls_text else "nara-catalog-title")
    for name in ("subject", "author", "material", "presumed_owner", "inv_no", "cat_no", "depot_possessor",
                 "depot_cat", "arrival_condition", "identifying_marks", "description", "bibliography",
                 "claim_no", "neg_no", "file_no", "movements"):
        text, conf = _val(front, name)
        attrs[name] = _field(text, _clean(text), "whitespace-1", conf, src_f)
    for name in ("copies_forwarded", "history_ownership", "condition_repair", "location"):
        text, conf = _val(back, name)
        attrs[name] = _field(text, _clean(text), "whitespace-1", conf, src_b)

    # Identifiers from the number line and Identifying Marks (Linz, K, Hitler, ERR codes).
    ids = parse_identifiers(num_text, attrs["identifying_marks"]["original"])
    attrs["identifiers"] = ids
    for kind in ("linz_no", "k_no", "hitler_no"):
        vals = [i for i in ids if i["kind"] == kind]
        if vals:
            attrs[kind] = _field(vals[0]["text"], vals[0]["value"], ID_RULE, attrs["identifying_marks"]["confidence"],
                                 src_f)

    # The owner box, split into owner, country, basis, custody and 1949 disposition stamps.
    owner = parse_owner_box(attrs["presumed_owner"]["original"])
    attrs["presumed_owner"]["value"] = owner["owner"]
    attrs["presumed_owner"]["rule"] = OWNER_RULE
    attrs["presumed_owner"]["parts"] = owner["lines"]
    attrs["owner_country"] = owner["country"]
    attrs["owner_identified_by"] = owner["basis"]
    attrs["custody"] = owner["custody"]
    attrs["disposition_stamp"] = owner["disposition"]

    m_text, m_conf = _val(front, "measurements")
    dims = parse_dimensions(m_text)
    attrs["measurements"] = _field(m_text, dims, DIMS_RULE, m_conf, src_f)

    a_text, a_conf = _val(back, "arrival_date")
    arrival = parse_date(a_text)
    attrs["arrival_date"] = _field(a_text, arrival, DATE_RULE, a_conf, src_b)
    e_text, e_conf = _val(back, "exit")
    exit_ = parse_exit(e_text, series)
    attrs["exit"] = _field(e_text, exit_, EXIT_RULE, e_conf, src_b)
    records.append({"id": card_id, "subtype": "property_card", "attributes": attrs})

    # Scanned sides.
    for side, image in enumerate(card.get("images") or []):
        doc_id = f"mosaic:nara:source_document:{image.get('object_id') or f'{naid}-{side}'}"
        records.append({"id": doc_id, "subtype": "source_document", "attributes": {
            "source": SOURCE_KEY, "image_url": image.get("download_url") or image.get("url"), "side": ["front", "back"][side] if side < 2 else f"image {side + 1}",
            "microfilm": image.get("publication"), "roll": image.get("roll"), "frame": image.get("frame"),
            "sha256": image.get("sha256"), "access": "open"}})
        edges.append((doc_id, "document_of", card_id, {}))

    # The artwork.
    subject_text = attrs["subject"]["value"] or card.get("subject_verbatim")
    obj_id = card.get("artwork_key") or artwork_key(card)
    obj_attrs = {
        "source": SOURCE_KEY, "title": subject_text, "title_verbatim": attrs["subject"]["original"] or card.get("subject_verbatim"),
        "title_source": "card" if attrs["subject"]["original"] else "nara-catalog-title",
        "classification": attrs["classification"]["value"], "material": attrs["material"]["value"],
        "artist_verbatim": attrs["author"]["original"],
        "catalog_associated_name": card.get("associated_name_verbatim"),
        "munich_no": card.get("munich_no"), "access": "open",
    }
    if dims:
        obj_attrs.update({k: v for k, v in dims.items() if k.startswith("dim_")})
        obj_attrs["dimensions_verbatim"] = dims["text"]
        obj_attrs["dimensions_basis"] = dims["basis"]
        obj_attrs["normalised_by"] = DIMS_RULE
    records.append({"id": obj_id, "subtype": "artwork", "attributes": obj_attrs})
    edges.append((card_id, "describes", obj_id, {}))

    # Actors with roles.
    actors: list[dict[str, Any]] = []
    artist = attrs["author"]["original"]
    if _clean(artist):
        actors.append(_actor(artist, "artist", card_id, attrs["author"]["confidence"], src_f))
    # NARA's indexers' "Associated name": often the artist, sometimes an owner
    # or dealer, so it gets its own role. "[Blank]" marks an empty name part.
    assoc = _clean((card.get("associated_name_verbatim") or "").replace("[Blank]", ""))
    if assoc:
        actors.append(_actor(assoc, "associated_name_nara_index", card_id, None, "nara-catalog-associated-name"))
    # The presumed owner is the owner lines only (all of them); disposition
    # stamps, the country and the identification basis stay attributes.
    if owner["owner"]:
        actors.append(_actor(owner["owner"], "presumed_owner", card_id, attrs["presumed_owner"]["confidence"], src_f))
    poss = _clean(" ".join((attrs["depot_possessor"]["original"] or "").splitlines()))
    if poss:
        actors.append(_actor(poss, "depot_possessor", card_id, attrs["depot_possessor"]["confidence"], src_f))
    seen = set()
    for a in actors:
        if a["id"] not in seen:
            records.append({k: v for k, v in a.items() if not k.startswith("_")})
            seen.add(a["id"])
        edges.append((card_id if a["_role"] != "artist" else obj_id, "involves_party", a["id"],
                      {"role": a["_role"], "name_verbatim": a["attributes"]["name_verbatim"],
                       "confidence": a["_confidence"], "source": a["_source"]}))

    # Provenance events.
    seq = 0
    events: list[dict[str, Any]] = []
    for ev in parse_history_events(attrs["history_ownership"]["original"], attrs["condition_repair"]["original"]):
        ev["source"] = src_b
        events.append(ev)
    if arrival or a_text:
        events.append({"event_type": "collecting_point_intake", "party_name": "Munich Central Collecting Point",
                       "party_role": "received by", "date": arrival, "text": a_text, "rule": DATE_RULE, "source": src_b})
    if exit_:
        events.append({"event_type": exit_["event_type"], "party_name": exit_["destination"],
                       "party_role": "released to", "date": exit_["date"], "text": e_text,
                       "rule": exit_["rule"], "source": src_b})
    for ev in events:
        seq += 1
        d = ev["date"] or {}
        ev_id = f"mosaic:nara:provenance_event:{naid}-{seq}"
        records.append({"id": ev_id, "subtype": "provenance_event", "attributes": {
            "source": SOURCE_KEY, "sequence": seq, "event_type": ev["event_type"],
            "party_name": ev["party_name"], "party_role": ev["party_role"], "outcome": ev.get("outcome"),
            "date_text": d.get("text"), "earliest_start": d.get("earliest"), "latest_start": d.get("latest"),
            "earliest_end": d.get("earliest"), "latest_end": d.get("latest"),
            "date_qualifier": d.get("qualifier"),
            "start_year": int(d["earliest"][:4]) if d.get("earliest") else None,
            "end_year": int(d["latest"][:4]) if d.get("latest") else None,
            "uncertain": not d or d.get("qualifier") != "exact",
            "text_verbatim": ev["text"], "normalised_by": ev["rule"], "source_basis": ev["source"],
            "derived_from": card_id}})
        edges.append((ev_id, "provenance_of", obj_id, {}))
        edges.append((ev_id, "derived_from", card_id, {}))
    return records, edges
