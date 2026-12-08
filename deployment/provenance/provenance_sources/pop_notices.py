"""Read saved notices from POP, the French culture ministry's heritage platform.

The Rose-Valland base holds two kinds of notice: MNR works (recovered after the war, held by
French museums) and Jeu de Paume works (seen at the Paris depot under the Occupation). A saved
page is the whole web page, so this reads its labelled fields and leaves the page furniture.

A Munich number in a notice is an extraction, not a fact, and each is kept with its sentence.
Two readers make them. ``labelled-1`` reads the lines of the "Autres numéros" field that say what
a number is: "11233 : numéro du Central Collecting Point de Munich." ``munich-near-2`` reads free
text near the word Munich. Its first version gave 209 notices, 190 with one number; of the 143 of
those that match a Munich number we hold, 135 were right on review and 8 had picked up a Linz,
dealer or other number. It also misses a number split from "Munich" by a semicolon.

Since that review it reads a number written with a space ("41 600"), reads every number of a
plural ("les numéros 13431 et 13437"), no longer fires on the end of a word such as "Milano", and
reads nothing from a number it would have to cut ("41.600", "1234567"). ``names_depot`` is true
only when the text says the number was recorded at the depot: "Collecting Point de Munich", then
the number straight away or after a word for recording it, with no other "Munich", no line break,
no other list's name and no range in between.

No database, no network and no model: only the standard library.
"""
from __future__ import annotations

import collections
import gzip
import html
import io
import json
import re
from html.parser import HTMLParser
from typing import Any, Iterator, Mapping, Optional

#: The field labels read. A notice can repeat a label; the first is kept.
TITLE, ARTIST, DIMENSIONS, HISTORY = "Titre", "Auteur / exécutant / collecteur", "Dimensions", "Historique"
INVENTORY = "Numéro d'inventaire"
#: A labelled field that is the ministry's warning, not a statement about the work.
NOT_READ_FOR_NUMBERS = ("Avertissement",)
OTHER_NUMBERS = "Autres numéros"
_SPACE = r"[ \u00a0\u202f]"
_ONE = rf"(?:\d{{1,3}}{_SPACE}\d{{3}}(?!\d)(?:/\d+)?|\d{{1,6}}(?:/\d+)?)(?!\d|[.,]\d)"
MUNICH = re.compile(
    r"Munich[^.;]{0,140}?(?:sous le |avec le |portant le )?(?<!\w)(num[ée]ros?|n°|no\.?)\s*(" + _ONE + ")",
    re.I)
#: A further number after the first: "13431 et 13437", "1, 2 ou 3", or "1234/1 et 2".
_MORE = re.compile(rf"(\s*,\s*|\s+(?:et|ou)\s+)({_ONE})")
#: A word straight after a number, as in "et 3 tableaux" or ", 12 mai": then it counts something.
_WORD_NEXT = re.compile(r"\s*(?!(?:et|ou)\s)[^\W\d_]")
#: A span of numbers, which this reader does not expand.
_RANGE_NEXT = re.compile(r"\s*(?:à|au|-|–)\s*\d")
#: A longest sub-number. Anything longer after a slash is a second number: "13431/13437".
_LONGEST_SUB = 3
_PLAIN_SPACE = r"[ \t\u00a0\u202f]"
#: A line of "Autres numéros" that says it holds Munich depot numbers.
LABELLED = re.compile(
    rf"^{_PLAIN_SPACE}*(\d[\d/ \u00a0\u202f]*(?:{_PLAIN_SPACE}(?:et|ou){_PLAIN_SPACE}[\d/ \u00a0\u202f]*\d)*)"
    rf"{_PLAIN_SPACE}*:{_PLAIN_SPACE}*"
    r"(?:num[ée]ros?\s+)?(?:du\s+)?(?:Central\s+Collecting\s+Point|CCP)\s+(?:de\s+)?Munich", re.I)
#: The depot, ending where a "Munich" starts.
_DEPOT = re.compile(r"(?:Collecting\s+Point|\bCCP)(?:\s+(?:de|à))?\s*$", re.I)
#: Between "Munich" and the number: nothing but punctuation, or a word for recording it.
_RECORDED = re.compile(r"^[\s,(:]*$|enregistr|inventori|inscrit|\bsous\s+les?\b", re.I)
#: Words between "Munich" and a number that make it some other place's or list's number.
_ANOTHER_LIST = re.compile(r"Linz|Aussee|Berchtesgaden|Dorotheum|convoi|Posen", re.I)
#: Bumped when a reader changes, so each extraction names the reader that made it.
PATTERN_VERSION = "munich-near-2"
LABELLED_VERSION = "labelled-1"
SENTENCE_LIMIT = 400
_SENTENCE_END = re.compile(r"(?<=[.!?;])\s|\n")
_NOT_FOUND = "Page non trouv"
_PAGE_SUFFIX = " - POP - Plateforme Ouverte du Patrimoine"


def read_lines(data: bytes, counts: collections.Counter, name: str) -> Iterator[Mapping[str, Any]]:
    """The rows of a gzipped JSON-lines file whose tail may be cut off. The cut is counted, and
    so is a line that is not JSON: it can only be the last one before the cut."""
    stream = gzip.GzipFile(fileobj=io.BytesIO(data))
    while True:
        try:
            line = stream.readline()
        except EOFError:
            counts[f"{name}_file_cut_short"] += 1
            return
        if not line:
            return
        try:
            yield json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            counts[f"{name}_lines_unreadable"] += 1


class _Fields(HTMLParser):
    """Each labelled field of a notice page: a bold label, then the text of the next block."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.fields: dict[str, list[str]] = {}
        self.page_title: list[str] = []
        self._tags: list[tuple[str, str]] = []  # open tags and what they are for
        self._text: list[str] = []
        self._label: Optional[str] = None
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag in ("script", "style", "template"):
            self._skip += 1
            return
        if self._skip or tag in ("meta", "link", "img", "br", "hr", "input"):
            return
        role = ""
        if tag == "title":
            role = "title"
        elif tag == "div" and "fr-text--bold" in (dict(attrs).get("class") or ""):
            role, self._text = "label", []
        elif tag == "div" and self._label is not None and not any(r == "value" for _, r in self._tags):
            role, self._text = "value", []
        self._tags.append((tag, role))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "template"):
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        for index in range(len(self._tags) - 1, -1, -1):
            if self._tags[index][0] == tag:
                role = self._tags[index][1]
                del self._tags[index:]
                self._close(role)
                return

    def _close(self, role: str) -> None:
        text = "".join(self._text).strip()
        if role == "label":
            self._label = text
        elif role == "value":
            self.fields.setdefault(self._label or "", []).append(text)
            self._label = None

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if any(r == "title" for _, r in self._tags):
            self.page_title.append(data)
        elif any(r in ("label", "value") for _, r in self._tags):
            self._text.append(data)


def is_real(page: str) -> bool:
    """A saved page is a notice when its title does not say the page was not found."""
    found = re.search(r"<title>(.*?)</title>", page, re.S)
    return found is not None and _NOT_FOUND not in found.group(1)


def sentence_around(text: str, start: int, end: int) -> str:
    """The sentence holding text[start:end], cut to SENTENCE_LIMIT around the match."""
    left = 0
    for found in _SENTENCE_END.finditer(text, 0, start):
        left = found.end()
    after = _SENTENCE_END.search(text, end)
    right = after.start() if after else len(text)
    if right - left > SENTENCE_LIMIT:
        left, right = max(left, end - SENTENCE_LIMIT // 2), min(right, end + SENTENCE_LIMIT // 2)
    return " ".join(text[left:right].split())


def _clean(number: str) -> str:
    return re.sub(r"\s", "", number)


def _expand(parts: list[str]) -> list[str]:
    """Numbers from what a record wrote: "13431/13437" is two, and in "1234/1 et 2" the 2 is a
    sub-number of 1234."""
    out: list[str] = []
    for part in parts:
        base, _, tail = part.partition("/")
        if len(tail) > _LONGEST_SUB:
            out += [base, tail]
        elif out and not tail and "/" in out[-1] and len(part) <= _LONGEST_SUB:
            out.append(out[-1].split("/")[0] + "/" + part)
        else:
            out.append(part)
    return out


def _free_text_numbers(found: re.Match) -> list[str]:
    """The number a match read, and any that follow it. A plural can go on; after a singular,
    only "et" and a sub-number can, as in "n° 1234/1 et 2". A short number followed by a word
    counts something else. Nothing is built that the text does not write."""
    parts, end = [_clean(found.group(2))], found.end()
    plural = (found.group(1).lower().rstrip(".").endswith("s")
              or found.string[:found.start(1)].lower().rstrip().endswith(" les"))
    while (more := _MORE.match(found.string, end)) is not None:
        number, end = _clean(more.group(2)), more.end()
        short = len(number) <= _LONGEST_SUB and "/" not in number
        if short and _WORD_NEXT.match(found.string, end):
            break
        if not plural and not (short and "/" in parts[-1] and "et" in more.group(1)):
            break
        parts.append(number)
    return _expand(parts)


def _labelled_numbers(found: re.Match) -> list[str]:
    return _expand([_clean(n) for n in re.split(r"\s(?:et|ou)\s", found.group(1)) if n.strip()])


def _tied_to_depot(found: re.Match) -> bool:
    """Whether the text says this number was recorded at the Munich depot."""
    gap = found.string[found.start() + len("Munich"):found.start(1)]
    return (bool(_DEPOT.search(found.string[:found.start()])) and bool(_RECORDED.search(gap))
            and "\n" not in gap and "munich" not in gap.lower()
            and not _ANOTHER_LIST.search(found.group(0))
            and not _RANGE_NEXT.match(found.string, found.end()))


def munich_numbers(fields: Mapping[str, list[str]]) -> list[dict[str, Any]]:
    """Each distinct number read, with the field and sentence of its hit. When a number is read
    twice, a hit that ties it to the depot is kept over one that does not."""
    out: dict[str, dict[str, Any]] = {}

    def keep(number: str, name: str, pattern: str, depot: bool, sentence: str) -> None:
        if number not in out or (depot and not out[number]["names_depot"]):
            out[number] = {"number": number, "found_in": name, "pattern": pattern, "names_depot": depot,
                           "sentence_verbatim": sentence}

    for name, texts in fields.items():
        if name in NOT_READ_FOR_NUMBERS:
            continue
        for text in texts:
            if name == OTHER_NUMBERS:
                for line in text.split("\n"):
                    if (found := LABELLED.match(line)) is not None:
                        for number in _labelled_numbers(found):
                            keep(number, name, LABELLED_VERSION, True, " ".join(line.split()))
            for found in MUNICH.finditer(text):
                depot = _tied_to_depot(found)
                sentence = sentence_around(text, found.start(), found.end())
                for number in _free_text_numbers(found):
                    keep(number, name, PATTERN_VERSION, depot, sentence)
    return [out[k] for k in sorted(out)]


def read_notice(ref: str, page: str) -> dict[str, Any]:
    """The fields kept from one real notice, and every number the pattern finds in it."""
    parser = _Fields()
    parser.feed(page)
    fields = parser.fields
    first = lambda name: (fields.get(name) or [None])[0] or None
    title = html.unescape("".join(parser.page_title)).replace(_PAGE_SUFFIX, "").strip()
    return {"ref": ref, "title": first(TITLE) or title, "artist_verbatim": first(ARTIST),
            "inventory_number": first(INVENTORY), "dimensions_verbatim": first(DIMENSIONS),
            "provenance_verbatim": first(HISTORY), "numbers": munich_numbers(fields), "fields": fields}
