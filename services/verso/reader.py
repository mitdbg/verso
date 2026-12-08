"""What a reader sees of a work: one English sentence per stop, on a rail, with one numbered mark per place.

This module changes no data rule. It reads a work's stops and lines as ``works.py`` numbers them and only says them in
English. The sentence is the translation of the stop's French sentence (``translations-en.json`` in the findings folder,
keyed by the whitespace-normalised French), or the museum's own English. Bold names and price chips are found in that
English by rule (``segments``); where none is found the sentence is plain. A short note on a name is written from the
source cited beside it in ``KNOWN`` and says what the person or place was, never anything about one painting.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

TRANSLATIONS = "translations-en.json"
SAME_KM = 3.0

#: The names that carry a short note, once per page. Any other name carries none. ``source`` is shown on How we know.
KNOWN: tuple[dict[str, str], ...] = (
    {"key": "almas", "name": "Maria Almas Dietrich", "match": r"Maria Almas(?:[- ]Dietrich)?|Almas[- ]Dietrich",
     "note": "A Munich art dealer who supplied Hitler’s planned museum at Linz.",
     "source": "Wikipedia, Maria Almas-Dietrich", "url": "https://en.wikipedia.org/wiki/Maria_Almas-Dietrich"},
    {"key": "haberstock", "name": "Karl Haberstock", "match": r"(?:Karl )?Haberstock",
     "note": "A Berlin art dealer who traded in art looted by the Nazis.",
     "source": "Wikipedia, Karl Haberstock", "url": "https://en.wikipedia.org/wiki/Karl_Haberstock"},
    {"key": "linz", "name": "The Linz museum", "match": r"(?:the )?(?:Linz [Mm]useum|[Mm]useum (?:of|at|in) Linz|Führermuseum)",
     "note": "The museum Hitler planned for Linz, Austria. It was never built.",
     "source": "Wikipedia, Führermuseum", "url": "https://en.wikipedia.org/wiki/F%C3%BChrermuseum"},
    {"key": "goering", "name": "The Goering collection", "match": r"(?:the )?(?:Hermann )?G(?:oe|ö)ring(?: [Cc]ollection)?",
     "note": "The art collection of the Nazi leader Hermann Goering, much of it looted from occupied Europe and kept at his Carinhall estate.",
     "source": "Wikipedia, Carinhall", "url": "https://en.wikipedia.org/wiki/Carinhall"},
    {"key": "aussee", "name": "Alt Aussee", "match": r"Alt[- ]?Aussee",
     "note": "An Austrian salt mine where the Nazis stored looted art.",
     "source": "Wikipedia, Altaussee", "url": "https://en.wikipedia.org/wiki/Altaussee"},
    {"key": "ccp", "name": "Munich Central Collecting Point", "match": r"Munich (?:Central )?Collecting Point|Central Collecting Point(?: (?:of|at|in) Munich)|Central Collecting Point(?! (?:of|at|in|de) )",
     "note": "Where the US Army gathered, photographed and sent back recovered art after the war.",
     "source": "Wikipedia, Munich Central Collecting Point", "url": "https://en.wikipedia.org/wiki/Munich_Central_Collecting_Point"},
    {"key": "err", "name": "ERR", "match": r"\bERR\b|Einsatzstab",
     "note": "The Nazi Party taskforce led by Alfred Rosenberg that seized art and books in occupied countries.",
     "source": "Wikipedia, Reichsleiter Rosenberg Taskforce", "url": "https://en.wikipedia.org/wiki/Reichsleiter_Rosenberg_Taskforce"},
    {"key": "mnr", "name": "MNR", "match": r"\bMNR\b",
     "note": "Works found abroad after the war and brought back to France. French museums look after them; the state does not own them.",
     "source": "Wikipédia, Musées nationaux récupération", "url": "https://fr.wikipedia.org/wiki/Mus%C3%A9es_nationaux_r%C3%A9cup%C3%A9ration"},
)
_KNOWN = [(k, re.compile(k["match"])) for k in KNOWN]
#: These names are bold when they appear; the two abbreviations are only explained, since they stand beside numbers.
_BOLD_KNOWN = [rx for k, rx in _KNOWN if k["key"] not in ("err", "mnr")]

#: Wartime dealers and buyers whose other works a page offers under "More with". The count a page shows is the number of
#: French notices whose Historique text contains the ``match`` words, the French text being what every notice has.
DEALERS: tuple[dict[str, str], ...] = (
    {"slug": "almas-dietrich", "name": "Maria Almas Dietrich", "them": "her", "match": r"Almas"},
    {"slug": "haberstock", "name": "Karl Haberstock", "them": "him", "match": r"Haberstock"},
    {"slug": "goering", "name": "Hermann Goering", "them": "him", "match": r"G(?:oe|ö)ring"},
    {"slug": "rochlitz", "name": "Gustav Rochlitz", "them": "him", "match": r"Rochlitz"},
    {"slug": "hofer", "name": "Walter Andreas Hofer", "them": "him", "match": r"Walter (?:Andreas )?Hofer"},
    {"slug": "lohse", "name": "Bruno Lohse", "them": "him", "match": r"Lohse"},
    {"slug": "muhlmann", "name": "Kajetan Mühlmann", "them": "him", "match": r"M(?:ü|ue)hlmann"},
    {"slug": "gurlitt", "name": "Hildebrand Gurlitt", "them": "him", "match": r"Gurlitt"},
)

_PRICE = re.compile(r"(?:[£$]\s?\d[\d,.]*\d|\b(?:\d{1,3}(?:[ ,.  ]\d{3})+|\d+)\s?(?:FF|F|francs?|RM|Reichsmarks?|florins|guilders|gulden|dollars|livres|pounds)\b)")
_WORD = r"[A-ZÀ-Ý][a-zà-ÿ’'-]+"
_INITIAL = r"[A-ZÀ-Ý]\."
#: A name the generic rule may bold: a person's, two or more capitalised words after one of these words. Words are single
#: tokens with no full stop (an initial is the one exception), so a name never runs across the end of a sentence.
_NAME = re.compile(rf"\b(?:by|from|to|with|at|through|via)\s+(?:the\s+)?({_WORD}(?:\s(?:(?:de|du|des|d’|van|von|der|di|la|le)\s)?(?:{_WORD}|{_INITIAL}))+)")
#: Text after a name that says the name goes on: bold takes the whole name or nothing.
_GOES_ON = re.compile(r"\s+(?:(?:de|du|des|d’|et|and|of|&|van|von|der|di|la|le|für|for)\s+)?[A-ZÀ-Ý]")
_CAP_BEFORE = re.compile(r"[A-ZÀ-Ý][\w’'.-]*\s+$")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
#: Words that make a capitalised run an institution, a thing or a place: those are left plain.
_NOT_PERSON = {*_MONTHS, "world", "war", "register", "volume", "second", "first", "commission", "reichsmarschall", "museum", "musée", "gallery", "galerie", "galleries", "collection", "foundation",
               "office", "department", "ministry", "service", "art", "arts", "fine", "history", "research", "selection", "works", "hôtel", "hotel", "point", "central", "bank", "company", "institute", "national",
               "state", "archives", "library", "university", "church", "palace", "château", "castle", "street", "rue", "avenue", "new", "york", "san", "los", "saint", "sainte", "baron", "count", "dr", "documentation", "embassy", "chancellery", "dienststelle", "consulate", "administration", "government", "kunsthandel",
               "restitution", "recovery", "compensation", "victims", "spoliation", "union", "fund", "trust", "sons", "brothers", "sale", "property", "estate", "heirs", "family", "france", "germany", "england", "italy", "austria", "belgium", "holland"}
_MONTH_ABBR = {"January": "Jan.", "February": "Feb.", "March": "Mar.", "April": "Apr.", "May": "May", "June": "June", "July": "July", "August": "Aug.", "September": "Sept.", "October": "Oct.", "November": "Nov.", "December": "Dec."}
_MONTH_NO = dict(enumerate(_MONTHS, 1))
_DATE = re.compile(rf"(?:(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*[-–]\s*(\d{{1,2}})(?:st|nd|rd|th)?)?\s+)?({'|'.join(_MONTHS)})(?:\s+(\d{{1,2}}),)?\s+(\d{{4}})")
_BRACKETED = re.compile(r"\([^()]*\)")
_NOT_EVENT = re.compile(r"(?:\bwho\s+)?\b(?:died|born)\b[^,.;]*|\bResearch\b[^.;]*\b(?:in|by)\s+\d{4}|\bdated\s+[^,.;]*\d{4}|\bcatalogue\s+of\s+\d{4}", re.I)
_DMY = re.compile(r"^(by )?(\d{1,2})\.(\d{1,2})\.(\d{2})$", re.I)
_FOOTNOTE = re.compile(r"\s*\(\d{1,2}\)")
_PROSE_FIELDS = ("Historique", "Ownership step", "Ownership step: text", "Ownership step: place")


def norm(words: str) -> str:
    return " ".join(words.split())


class ReaderError(RuntimeError):
    """The reader pages cannot be served as built: the English of the French notices is missing."""


def load_translations(root: Path) -> dict[str, str]:
    """The English of each French sentence. A missing or unreadable file is an error, not a page quietly in French. A file
    that lacks one sentence leaves that one sentence in French."""
    path = root / TRANSLATIONS
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReaderError(f"the English of the French notices is missing: {TRANSLATIONS} could not be read from the findings folder ({type(error).__name__})") from error


def display_artist(artist: Optional[str]) -> str:
    """"COURBET Gustave (dit x)" as a reader says it, "Gustave Courbet". A name not in that form is left as written."""
    text = re.sub(r"\s*\(.*?\)\s*$", "", (artist or "").strip())
    found = re.match(r"^([A-ZÀ-Ý'’ -]{2,}?)\s+([A-ZÀ-Ý][a-zà-ÿ].*)$", text)
    if found:
        family = re.sub(r"(^|[ '’-])(\w)(\w*)", lambda m: m[1] + m[2].upper() + m[3].lower(), found[1].lower())
        return f"{found[2]} {family}"
    return text


def tidy(sentence: str) -> str:
    """The notice's footnote numbers go, a trailing semicolon is a full stop, and the sentence starts with a capital."""
    text = _FOOTNOTE.sub("", sentence).strip()
    text = re.sub(r"[;,:]$", ".", text)
    return text[:1].upper() + text[1:]


def _whole(sentence: str, start: int, end: int) -> bool:
    """Whether a span is a whole name: no capitalised word just before it, and nothing after it that continues the name."""
    return not _CAP_BEFORE.search(sentence[:start]) and not _GOES_ON.match(sentence[end:])


def _person_end(run: str, skip: frozenset[str]) -> Optional[int]:
    """The length of a capitalised run if it can be a person's name, or None. A possessive "’s" at the end is left out."""
    tokens = run.split()
    if tokens[-1].endswith("."):
        return None
    if any(t.lower().rstrip(".") in _NOT_PERSON or t in _MONTHS or t.lower().rstrip(".") in skip for t in tokens):
        return None
    if any(re.search(r"[’']s$", t) for t in tokens[:-1]):
        return None
    return len(run) - 2 if re.search(r"[’']s$", tokens[-1]) else len(run)


def segments(sentence: str, places: tuple[str, ...] = (), skip: frozenset[str] = frozenset()) -> list[dict[str, str]]:
    """The sentence in pieces: ``{"t": plain}``, ``{"b": a name}``, ``{"p": a price}``. Prices win over names, the longest
    name over a shorter one inside it. A name is a known name, a depot in ``places``, or a person's name: two or more
    capitalised words after "by", "from", "to", "with", "at", "through" or "via", none of them an institution's word or a
    word of a place in ``skip``. A name is bold whole, or not at all; less bold that is always right is the aim."""
    spans: list[tuple[int, int, str]] = [(m.start(), m.end(), "p") for m in _PRICE.finditer(sentence)]
    found: list[tuple[int, int]] = []
    for rx in _BOLD_KNOWN:
        found += [m.span() for m in rx.finditer(sentence)]
    for place in places:
        if place:
            found += [m.span() for m in re.finditer(re.escape(place), sentence)]
    for m in _NAME.finditer(sentence):
        length = _person_end(m[1], skip)
        if length is not None:
            found.append((m.start(1), m.start(1) + length))
    for start, end in sorted(found, key=lambda s: (s[0], s[0] - s[1])):
        if _whole(sentence, start, end) and not any(start < e and s < end for s, e, _ in spans):
            spans.append((start, end, "b"))
    out: list[dict[str, str]] = []
    at = 0
    for start, end, kind in sorted(spans):
        if start > at:
            out.append({"t": sentence[at:start]})
        out.append({kind: sentence[start:end]})
        at = end
    if at < len(sentence):
        out.append({"t": sentence[at:]})
    return out


def known_in(sentence: str) -> list[dict[str, str]]:
    """The known names a sentence mentions, in the order it mentions them."""
    hits = [(m.start(), k) for k, rx in _KNOWN for m in [rx.search(sentence)] if m]
    return [k for _, k in sorted(hits, key=lambda h: h[0])]


def note_for_place(name: str) -> Optional[str]:
    return next((k["note"] for k, rx in _KNOWN if k["key"] in ("aussee", "ccp") and rx.search(name)), None)


def nice_date(words: Optional[str]) -> str:
    """A date as the records write it, for the rail: "by 15.7.45" reads "By 15 July 1945"."""
    if not words:
        return ""
    if words == "today":
        return ""
    found = _DMY.match(words)
    if found and 1 <= int(found[3]) <= 12:
        month = _MONTH_NO[int(found[3])]
        return f"{'By ' if found[1] else ''}{int(found[2])} {_MONTH_ABBR[month]} 19{found[4]}"
    return words[:1].upper() + words[1:]


def event_text(sentence: str) -> str:
    """The sentence without its brackets, its births and deaths, and any research reported: a year there is not a date of the event."""
    return _NOT_EVENT.sub(" ", _BRACKETED.sub(" ", sentence))


def sentence_date(sentence: str, year: Optional[int]) -> Optional[str]:
    """The fullest date the sentence itself gives for the stop's year, outside any citation."""
    if year is None:
        return None
    for m in _DATE.finditer(event_text(sentence)):
        if int(m[5]) == year:
            day = f"{m[1]}–{m[2]}" if m[2] else (m[1] or m[4])
            return f"{day + ' ' if day else ''}{_MONTH_ABBR[m[3]]} {m[5]}"
    return None


def rail_date(words: Optional[str], sentence: str, year: Optional[int], translated: bool) -> str:
    """The date on the rail. For a sentence from a French notice it is only what the sentence states as the event's date: a
    year or range the sentence does not state, or states only in a citation, is shortened to the year it does state, or
    left out. A card's date and a museum's own date field are the record's date, and are shown as written."""
    full = nice_date(words)
    if not translated or not words:
        return full
    card = _DMY.match(words)
    if card:
        # A card's date stands beside a sentence with no date of its own; a sentence that dates the event some other year wins.
        stated = re.findall(r"\d{4}", event_text(sentence))
        return full if not stated or f"19{card[4]}" in stated else (sentence_date(sentence, int(stated[0])) or stated[0])
    years = re.findall(r"\d{4}", words)
    if not years:
        return full
    text = event_text(sentence)
    stated = set(re.findall(r"\d{4}", text))
    if len(years) > 1 and all(y in stated for y in years) and _states_range(text, years[0], years[-1]):
        return full
    first = next((y for y in years if y in stated), None)
    return (sentence_date(sentence, int(first)) or first) if first else ""


def _states_range(text: str, a: str, b: str) -> bool:
    """Whether the sentence gives two years as one span: "from A to B", "A-B", "in A and until B", "A, and remained there until B"."""
    return bool(re.search(rf"\b{a}\b[^.;,]{{0,40}}?\b(?:to|until)\b[^.;,]{{0,25}}?\b{b}\b|\b{a}\s*[-–]\s*{b}\b", text))


def year_after_place(words: Optional[str], written: Optional[str]) -> Optional[int]:
    """The year a sentence gives right after naming a place, before any later clause: "déposé au musée de Mâcon par arrêté du
    8 avril 1954"."""
    if not words or not written or written not in words:
        return None
    tail = re.split(r"[;,]\s*(?:puis|et|il|elle)\b", event_text(words[words.index(written) + len(written):]))[0]
    found = re.search(r"\b(1[5-9]\d{2}|20\d{2})\b", tail)
    return int(found[1]) if found else None




def card_sentence(quote: dict[str, Any], stop: dict[str, Any]) -> Optional[str]:
    """What a card's or a museum's field says, in a plain sentence: the fields hold no sentence of their own."""
    place = stop["place"]["name"] if stop.get("place") else ""
    field = quote["field"]
    if field == "Depot":
        return f"Held at the {place} depot." if place else quote.get("words")
    if field == "Exit":
        return f"Sent on to {place}." if place else "Left the collecting point."
    if field == "Series":
        return f"Arrived at the {place}."
    if field == "In Paris":
        return "Recorded in Paris."
    if field == "Museum" and (quote.get("date_words") or "").startswith("Acquired"):
        return f"Acquired by the {place}."
    if field in ("Museum", "Localisation", "Établissement affectataire", "Autres numéros"):
        return None
    return quote.get("words")


def place_marks(stops: list[dict[str, Any]], km) -> tuple[list[dict[str, Any]], dict[int, int]]:
    """One numbered mark per place, however many stops are there. Paperwork at a place the work is not held at makes no
    mark. Returns the marks and, for each stop number, its mark's number."""
    marks: list[dict[str, Any]] = []
    of_stop: dict[int, int] = {}
    held = [s["place"] for s in stops if s["n"] is not None and s["now"]]
    for s in stops:
        if s["n"] is None or (s.get("paper") and not any(km(s["place"], h) < SAME_KM for h in held)):
            continue
        mark = next((m for m in marks if km(m["place"], s["place"]) < SAME_KM), None)
        if mark is None:
            mark = {"no": len(marks) + 1, "place": s["place"], "stops": []}
            marks.append(mark)
        elif mark["place"]["kind"] != "town" and s["place"]["kind"] == "town":
            mark["place"] = s["place"]
        mark["stops"].append(s)
        of_stop[s["n"]] = mark["no"]
    out = []
    for m in marks:
        words: list[str] = []
        stayed = next((s.get("since_n") for s in m["stops"] if s.get("since") is not None), None)
        for s in m["stops"]:
            if s["n"] == stayed or (s["now"] and s.get("since") is not None):
                continue
            year = s["year"] if s["year"] is not None else (f"by {s['span'][1]}" if s["span"] and s["span"][1] else None)
            if year is not None and str(year) not in words and not s["now"]:
                words.append(str(year))
        since = next((s["since"] for s in m["stops"] if s["now"] and s.get("since") is not None), None)
        # The year "to today" runs from must be the year the sentence gives this place, not an earlier step's in the sentence.
        origin = next((s for s in m["stops"] if s["n"] == stayed), None) or next((s for s in m["stops"] if s["now"]), None)
        given = [y for q in (origin or {}).get("quotes", []) if q["field"] == "Historique" for y in [year_after_place(q.get("words"), q.get("written"))] if y is not None]
        if since is not None and given and max(given) > since:
            since = max(given)
        if since is not None:
            words.append(f"{since} to today")
        elif any(s["now"] for s in m["stops"]):
            words.append("today")
        p = m["place"]
        out.append({"no": m["no"], "name": p["name"].replace(" Central Collecting Point", ""), "lat": p["lat"], "lon": p["lon"], "kind": p["kind"], "id": p["id"],
                    "dates": ", ".join(words), "now": any(s["now"] for s in m["stops"])})
    return out, of_stop


class Reader:
    """The translations, once read, and the French notices that name each dealer."""

    def __init__(self, root: Path):
        self.root = root
        self._english: Optional[dict[str, str]] = None
        self._named: Optional[dict[str, list[str]]] = None

    @property
    def english(self) -> dict[str, str]:
        if self._english is None:
            self._english = load_translations(self.root)
        return self._english

    def named(self, records: Any) -> dict[str, list[str]]:
        """Per dealer, the French notices whose Historique names them: the count "More with" shows."""
        if self._named is None:
            out: dict[str, list[str]] = {d["slug"]: [] for d in DEALERS}
            rules = [(d["slug"], re.compile(d["match"])) for d in DEALERS]
            for rid, body in records.db().execute("select id, body from records where kind = 'notice' order by id"):
                text = " ".join(f["value"] for f in json.loads(body).get("fields", []) if f["label"] == "Historique")
                for slug, rx in rules:
                    if rx.search(text):
                        out[slug].append(rid)
            self._named = out
        return self._named

    def sentence(self, quotes: list[dict[str, Any]], stop: dict[str, Any]) -> tuple[str, str, list[str], bool]:
        """The stop's words: (text, language, the French they come from, whether a template said it)."""
        prose = [q for q in quotes if q["field"] in _PROSE_FIELDS and q.get("words")]
        if prose:
            first = prose[0]["record_id"]
            texts = list(dict.fromkeys(q["words"] for q in prose if q["record_id"] == first))
            parts, french, lang = [], [], "en"
            for text, q in ((t, next(x for x in prose if x["words"] == t)) for t in texts):
                if q.get("lang") == "fr":
                    french.append(text)
                    done = self.english.get(norm(text))
                    parts.append(done if done else text)
                    lang = "fr" if not done or lang == "fr" else "en"
                else:
                    parts.append(text)
            return " ".join(tidy(p) for p in parts), lang, french, False
        for q in quotes:
            said = card_sentence(q, stop)
            if said:
                return said, "en", [], True
        return "", "en", [], True

    def story(self, stops: list[dict[str, Any]], lines: list[dict[str, Any]], fields: list[dict[str, str]], km, skip: frozenset[str] = frozenset()) -> dict[str, Any]:
        marks, of_stop = place_marks(stops, km)
        rows: list[dict[str, Any]] = []
        by_text: dict[str, dict[str, Any]] = {}
        machine = False
        for s in stops:
            text, lang, french, template = self.sentence(s["quotes"], s)
            no = of_stop.get(s["n"]) if s["n"] is not None else None
            if not text:
                continue
            machine = machine or bool(french and lang == "en")
            if text in by_text:
                row = by_text[text]
                if no is not None and no not in row["nos"]:
                    row["nos"].append(no)
                when = rail_date(s["year_words"], text, s["year"], bool(french))
                if when and when not in row["when"]:
                    row["when"] = f"{row['when']}, {when}" if row["when"] else when
                continue
            year = s["year"] if s["year"] is not None else (s["span"][1] if s["span"] and s["span"][1] else None)
            when = (sentence_date(text, s["year"]) if re.fullmatch(r"\d{4}", s["year_words"] or "") and not french else None) or rail_date(s["year_words"], text, s["year"], bool(french))
            prev = rows[-1] if rows else None
            # A step with no date and no place goes on from the sentence before it ("It was registered there under no. 4374").
            if prev and s["n"] is None and year is None:
                prev["text"] += f" {text}"
                prev["french"] += french
                continue
            # A card's bare field in the year of the row before it is that row's event, seen from the card.
            if prev and template and no is not None and prev["year"] == year and (not prev["nos"] or no in prev["nos"]):
                if no not in prev["nos"]:
                    prev["nos"].append(no)
                continue
            row = {"when": when, "year": year, "nos": [no] if no is not None else [], "text": text, "lang": lang, "french": french, "places": _bold_places(s)}
            rows.append(row)
            by_text[text] = row
        seen: set[str] = set()
        for row in rows:
            row["segs"] = segments(row["text"], tuple(row.pop("places")), skip)
            row["notes"] = [k["note"] for k in known_in(row["text"]) if k["key"] not in seen]
            seen.update(k["key"] for k in known_in(row["text"]))
        at = {m["no"]: m for m in marks}
        by_n = {s["n"]: s for s in stops if s["n"] is not None}
        routes = []
        for l in lines:
            a, b = of_stop.get(l["from"]), of_stop.get(l["to"])
            if a and b and a != b:
                # Two places of one sale's sentence are two addresses, not a trip: that line is dotted, always.
                routes.append({"from": [at[a]["lon"], at[a]["lat"]], "to": [at[b]["lon"], at[b]["lat"]], "solid": l["solid"] and not _one_sale(by_n[l["from"]], by_n[l["to"]])})
        values = {f["label"]: f["value"] for f in fields}
        local = [x.strip() for x in values.get("Localisation", "").split(";") if x.strip()]
        today = f"{local[0][:1].upper()}{local[0][1:]}, {local[-1]}" if len(local) > 1 else local[0] if local else None
        if today is None:
            now = next((m for m in marks if m["now"]), None)
            today = now["name"] if now else None
        french = [{"when": r["when"], "text": t} for r in rows for t in r["french"]]
        return {"rows": rows, "marks": marks, "routes": routes, "today": today, "machine": machine, "french": french,
                "incomplete": "incomplet" in values.get("Catégorie de MNR", "")}


_SALE = re.compile(r"\b(?:vend|revend|achet|acqui[st]|adjug|c[ée]d[ée]|sold|bought|purchased|acquired)\w*", re.I)
_MOVE = re.compile(r"\b(?:transport|envoy|exp[ée]di|transf[ée]r|rapatri|achemin|emport|sent|shipped|moved|transferred)\w*", re.I)


def _one_sale(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether two stops come from one sentence of a record that states a sale and no movement: two addresses, not a trip."""
    said = lambda s: {(q["record_id"], q["words"]) for q in s["quotes"] if q.get("words") and q["field"] in _PROSE_FIELDS}
    return any(_SALE.search(words) and not _MOVE.search(words) for _, words in said(a) & said(b))


def _bold_places(stop: dict[str, Any]) -> list[str]:
    """A stop's own place is bold where it is a depot or a collecting point. A town or a museum is left plain: its name in
    the English is often only part of a longer name."""
    if not stop.get("place") or stop["place"]["kind"] not in ("depot", "collecting"):
        return []
    return list(dict.fromkeys(q["written"] for q in stop["quotes"] if q.get("written") and q["field"] in _PROSE_FIELDS))
