"""Read the reviewed ALIU name list and find its names in ownership text.

Being named is a lead for a researcher, never evidence of wrongdoing or looting.

A surname alone is weak: Fischer, Hofer, Dietrich, Lange and Böhler are common. So a surname
counts only with support in the same sentence: a forename of the entry just before it or just
after it in "Surname, Forename" order; an initial of the entry; a city of the entry within a few
words after it. A firm or variant from the entry counts on its own. Anything else is stored as a
weak mention, which never decides the check.

What a record says of the person must agree with the entry, and a wrong person is worse than a
missed one, above all where the entry carries a persecuted note. A forename or initial the entry
does not have gives no match, before the surname or after it in list order: "Ludwig Fischer, Lucerne"
is not Theodor Fischer, "H.M. Cramer" is not Gustav Cramer, and "A.B.H. Goldschmidt" and "Goldschmidt,
A.B.H." are not Arthur Goldschmidt, for nothing says B and H are his. Nor does a title of the other
sex: "prince Vatchnadze" is not Princess Therese. A title for a woman fits only an entry headed
with one, so a woman the list heads by forename alone is missed there, which is the safe way to
fail. A couple is the exception: "M. and Mme Jules Féral" names him. A lone "M." is Monsieur or an
initial, with no telling which, so a city adds nothing to it unless M could open the entry's name;
before a full forename it is Monsieur. A letter with a full stop and no capital right before the
surname supports nothing, as machine reading can lose a capital: "durch a. Jandolo" is not Ugo.

Some forms are left, because ruling them out would cost more than it saves. A full forename before
"von" or "de", or before a variant: German nouns take capitals, so "Hans von Fischer, Lucerne" looks
like "Kartei von Fischer, Luzern", from the card index. A forename in lower case: "at giovanni Bellini
in Florence" looks like "at dealer Bellini". A name that goes on after the surname: "Hans Rudolph
Saabyes Samling" looks like "Julius Böhler Korr." A comma read for a full stop: "H, Cramer" looks like
"G,Wildenstein,Paris". An abbreviated forename not in _NO_END ends the sentence and hides itself:
"Alb. Cramer". And only one initial is read after a variant that is a bare name: "Contini Bonacossi, A.B."

A year is the record's own date when that is one year, such as a dated step. Otherwise it is read from
the sentence, the nearest after the match, leaving out bracketed life dates, prices and numbers.
It sets a period, because a dealer named in a 1925 sale is not the signal one named in 1941 is.

Standard library and yaml only: no database, no network, no model.
"""
from __future__ import annotations

import dataclasses
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional

import yaml

PATTERN = "aliu-name-2"
#: The reviewed list, beside this package.
NAMES_PATH = Path(__file__).resolve().parents[1] / "reference" / "aliu_biographical_index.yaml"
#: A city this many words after the surname still belongs to it.
CITY_REACH = 5
FORENAME_REACH = 3
#: The most of a sentence kept, centred on the match when it is long.
SENTENCE_LIMIT = 600
FIRST_WAR_YEAR, LAST_WAR_YEAR = 1933, 1945

_CITY_FORMS = {"munich": ("munich", "munchen"), "vienna": ("vienna", "wien", "vienne"),
              "cologne": ("cologne", "koln"), "lucerne": ("lucerne", "luzern"), "zurich": ("zurich",),
              "basle": ("basle", "basel", "bale"), "geneva": ("geneva", "geneve", "genf"),
              "bern": ("bern", "berne"), "hague": ("hague", "haag", "haye", "gravenhage"),
              "brussels": ("brussels", "bruxelles", "brussel"), "antwerp": ("antwerp", "anvers", "antwerpen"),
              "rome": ("rome", "roma", "rom"), "florence": ("florence", "firenze", "florenz"),
              "venice": ("venice", "venezia", "venise", "venedig"), "milan": ("milan", "milano", "mailand"),
              "genoa": ("genoa", "genova", "genes"), "turin": ("turin", "torino"),
              "lisbon": ("lisbon", "lisboa", "lisbonne"), "dusseldorf": ("dusseldorf",),
              "nice": ("nice", "nizza"), "frankfurt": ("frankfurt", "francfort")}
_TITLES = frozenset("""dr doctor prof professor herr herrn frau frl fraulein mr mrs ms miss mme madame mlle m monsieur mevr mej mevrouw
juffrouw mejuffrouw fru frk sir lady lord baron baronin count countess comte comtesse graf furst prince princess princesse the of from by to through and et und
von van de der den du la le des dem d l galerie gallery galleries kunsthandlung kunsthandel maison firma co cie company sons sold gift bought purchased purchase acquired with at for in aus an au
""".split())
#: Small words of a family name: "H. van der Cramer" states an initial, and "le prince de Vatchnadze" a title.
_PARTICLES = frozenset("von van de der den du la le des dem v vd d op ten ter te zu zur zum vom di da dal del della dalla dello degli dei dos das".split())
#: What can stand between a title and the surname it goes with: "Frau Dr. Cramer", "veuve de Pieter de Boer".
_PASSED = _PARTICLES | {"dr", "doctor", "prof", "professor"}
#: Titles that say who is meant. M is not here: it can be an initial.
_WOMEN = frozenset("""frau frl fraulein fraeulein mrs ms miss mme madame mlle mademoiselle lady dame mevrouw mevr mej juffrouw mejuffrouw
fru frk weduwe wed veuve vve witwe wwe widow signora signorina baronin baroness baronne baronessa barones freifrau freiin countess
comtesse contessa graefin grafin gravin grevinde vicomtesse viscountess marquise marchesa duchess duchesse herzogin hertogin furstin
princess princesse principessa prinzessin prinses""".split())
_MEN = frozenset("""herr herrn mr monsieur signor sir lord jonkheer baron barone freiherr count comte conte graf graaf grev greve vicomte
viscount earl marquis marchese duke duc herzog hertog furst prince principe prinz prins""".split())
#: German words written short, not initials in lower case: v. von, u. und, d. der, b. bei, z. zu.
_SHORT_WORDS = frozenset("vudbz")
_GENERATIONS = {"jr": "jr", "junior": "jr", "sr": "sr", "senior": "sr"}
_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*", re.UNICODE)
_YEAR = re.compile(r"(?<!\d)(1[6-9]\d\d|20[0-2]\d)(?!\d)")
#: A pair of years in brackets is most often a life: "Karl Haberstock (1874-1956)".
_LIFE = re.compile(r"[(\[]\s*\*?\s*\d{4}\s*[-–—]\s*\d{4}[^)\]]*[)\]]")
#: A number written as a price or a reference is no year.
_NOT_A_YEAR_BEFORE = re.compile(r"(?:^|[\s(,;])(?:n°|nos?\.?|nr\.?|inv\.?|num[ée]ro|RM|fl\.?|lot|\$|£)\s*$", re.IGNORECASE)
_NOT_A_YEAR_AFTER = re.compile(r"\s*(?:RM|F\b|francs|florins|fl\b|marks|dollars)", re.IGNORECASE)
#: Abbreviations that end in a full stop and do not end a sentence.
_NO_END = frozenset("wilh joh friedr ludw herm chr aug alex phil theod heinr gust geo chas thos wm mrs mevr mej mme mlle frl wed wwe vve prof capt gen slg coll ste rev hon dott sig".split())
#: A full stop ends a sentence unless it follows a word of one or two letters, or one of those abbreviations.
_SENTENCE_END = re.compile(r"(?<=[^\W\d_]{3})\.\s+(?=[A-ZÀ-Ý(\[«\"])|(?<=[\d\)\]])\.\s+(?=[A-ZÀ-Ý(\[«\"])"
                           r"|;\s+|\n+", re.UNICODE)


def fold(text: str) -> str:
    """Lower case, no accents, and one spelling of ö and ü: Böhler, Boehler and Bohler come out
    the same, as machine reading often loses the dots. Ä stays ae, or Paech would be Walter Pach."""
    text = text.replace("ß", "ss").replace("ẞ", "SS").replace("ä", "ae").replace("Ä", "Ae")
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower()
    return plain.replace("oe", "o").replace("ue", "u").replace("’", "'")


CITY_FORMS = {fold(key): tuple(fold(form) for form in forms) for key, forms in _CITY_FORMS.items()}


def _words(text: str) -> list[str]:
    return [m.group(0) for m in _WORD.finditer(text)]


def _fold_words(text: str) -> tuple[str, ...]:
    return tuple(fold(w) for w in _words(text))


def _is_title(word: str) -> bool:
    """A title or small word, not part of a name. One letter alone is an initial: the l and d of
    French elision carry an apostrophe, which ends the reading first."""
    return len(word) > 1 and word in _TITLES


@dataclasses.dataclass(frozen=True)
class Entry:
    """One name of the list, with what makes a mention of it count."""

    id: str
    name: str
    surname: tuple[str, ...]
    forenames: tuple[str, ...]
    cities: tuple[str, ...]
    phrases: tuple[tuple[str, ...], ...]  # firms and variants, each counts on its own
    role: str
    citation: str
    uncertain: Optional[str]
    city_counts: bool
    generation: Optional[str] = None
    persecuted: bool = False
    woman: bool = False  # the entry's heading gives a title for a woman
    variants: frozenset[tuple[str, ...]] = frozenset()  # the phrases that are forms of a person's name, not firms


@dataclasses.dataclass(frozen=True)
class Mention:
    """One sentence that names one entry."""

    name_id: str
    listed_name: str
    role: str
    citation: str
    matched_text: str
    basis: str  # forename, initial, city, firm or surname_only
    sentence: str
    found_in: str
    year: Optional[int]
    year_basis: Optional[str]
    period: str
    uncertain_entry: bool
    persecuted: bool = False


def period(year: Optional[int]) -> str:
    if year is None:
        return "unknown"
    return "before 1933" if year < FIRST_WAR_YEAR else "after 1945" if year > LAST_WAR_YEAR else "1933-1945"


def _city_forms(city: str) -> tuple[str, ...]:
    key = fold(city)
    return CITY_FORMS.get(key, (key,))


def _generation(name: str) -> Optional[str]:
    words = name.split()
    return "jr" if "Jr" in words else "sr" if "Sr" in words else None


def load(data: bytes) -> tuple[list[Entry], list[Mapping[str, Any]]]:
    """(the entries that can match, the entries held back). A file with a row missing its
    citation or surname, or two rows with one id, is refused."""
    raw = yaml.safe_load(data.decode("utf-8"))
    entries, held, seen = [], [], set()
    for row in raw["entries"]:
        for key in ("id", "name", "surname", "role", "section", "pages"):
            if not row.get(key):
                raise ValueError(f"name list: {row.get('id') or row} has no {key}")
        if row["id"] in seen:
            raise ValueError(f"name list: {row['id']} appears twice")
        seen.add(row["id"])
        if row.get("match", True) is False:
            if not row.get("held_back"):
                raise ValueError(f"name list: {row['id']} is held back with no reason")
            held.append(row)
            continue
        forms = [*row.get("firms", []), *row.get("variants", [])]
        if any(len(_words(v)) < 2 and "-" not in v for v in row.get("variants", [])):
            raise ValueError(f"name list: {row['id']} has a one-word variant, which is a surname alone")
        citation = f"{raw['source']}, {row['section']}, pp. {row['pages']}"
        entries.append(Entry(row["id"], row["name"], _fold_words(row["surname"]),
                             tuple(fold(f) for f in row.get("forenames", [])),
                             tuple(c for city in row.get("cities", []) for c in _city_forms(city)),
                             tuple(_fold_words(f) for f in forms if f), row["role"], citation,
                             row.get("uncertain"), row.get("city_counts", True), _generation(row["name"]), bool(row.get("persecuted")),
                             bool(_WOMEN.intersection(_fold_words(row["name"]))),
                             frozenset(_fold_words(v) for v in row.get("variants", []))))
    return entries, held


def sentences(text: str) -> list[str]:
    out, start = [], 0
    for end in _SENTENCE_END.finditer(text):
        words = _words(text[start:end.start()])
        if end.group(0).startswith(".") and words and fold(words[-1]) in _NO_END:
            continue
        out.append(text[start:end.start()])
        start = end.end()
    out.append(text[start:])
    return [s.strip() for s in out if s.strip()]


def _gap(tokens: list[Any], i: int) -> str:
    """What stands between one word and the next."""
    return tokens[i].string[tokens[i].end():tokens[i + 1].start()]


def _joined(tokens: list[Any], i: int) -> bool:
    """Could this word and the next stand in one name? Only spaces and full stops between them,
    or the hyphen of "J.-P."."""
    return not _gap(tokens, i).replace(".-", ".").strip(" . ")


def _is_initial(tokens: list[Any], i: int) -> bool:
    written = tokens[i].group(0)
    return len(written) == 1 and written.isupper()


def _initial_before(tokens: list[Any], i: int) -> bool:
    """Does an initial stand right before word i, in the same name?"""
    return i > 0 and _is_initial(tokens, i - 1) and _joined(tokens, i - 1)


def _lower_initial(tokens: list[Any], words: list[str], i: int) -> bool:
    """Is word i a letter that lost its capital in machine reading, as in "durch a. Jandolo"? Not a German
    word written short, nor a pair such as u.a."""
    written = tokens[i].group(0)
    return len(written) == 1 and written.islower() and words[i] not in _SHORT_WORDS \
        and _gap(tokens, i).lstrip().startswith(".") and not (i > 0 and len(words[i - 1]) == 1)


def _couple(tokens: list[Any], words: list[str], k: int) -> bool:
    """Does the title at word k follow "and"? In "M. and Mme Jules Féral" it is the wife's and the forename his."""
    return k > 0 and (words[k - 1] in ("and", "et", "und") or "&" in _gap(tokens, k - 1))


class Matcher:
    """The list, indexed by the first word of each form it looks for."""

    def __init__(self, entries: Iterable[Entry]) -> None:
        self.by_surname: dict[str, list[Entry]] = {}
        self.by_phrase: dict[str, list[tuple[tuple[str, ...], Entry]]] = {}
        for entry in entries:
            self.by_surname.setdefault(self._head(entry.surname), []).append(entry)
            for phrase in entry.phrases:
                self.by_phrase.setdefault(phrase[0], []).append((phrase, entry))

    @staticmethod
    def _head(surname: tuple[str, ...]) -> str:
        """The key word of a surname: "de Boer" is looked up under "boer"."""
        for word in surname:
            if word not in _TITLES:
                return word
        return surname[-1]

    def in_text(self, text: str, found_in: str, record_year: Optional[int] = None,
                year_basis: str = "record") -> list[Mention]:
        """Every mention in the text, strongest per entry and sentence."""
        out: list[Mention] = []
        for sentence in sentences(text):
            out.extend(self._in_sentence(sentence, found_in, record_year, year_basis))
        return out

    def _in_sentence(self, sentence: str, found_in: str, record_year: Optional[int],
                     year_basis: str) -> Iterator[Mention]:
        tokens = list(_WORD.finditer(sentence))
        words = [fold(m.group(0)) for m in tokens]
        found: dict[str, tuple[int, str, int, int, Entry]] = {}

        def keep(entry: Entry, rank: int, basis: str, start: int, end: int) -> None:
            if entry.id not in found or rank < found[entry.id][0]:
                found[entry.id] = (rank, basis, start, end, entry)

        for i, word in enumerate(words):
            for phrase, entry in self.by_phrase.get(word, ()):
                if tuple(words[i:i + len(phrase)]) == phrase and not self._longer_firm(tokens, words, i, phrase, entry) \
                        and not self._beside_a_variant(tokens, words, i, phrase, entry):
                    keep(entry, 0, "firm", i, i + len(phrase) - 1)
            for entry in self.by_surname.get(word, ()):
                if not tokens[i].group(0)[0].isupper():
                    continue
                span = self._surname_span(words, i, entry)
                if span is None:
                    continue
                basis = self._support(tokens, words, span, entry)
                if basis == "other_person":
                    continue
                keep(entry, 3 if basis == "surname_only" else 1, basis, self._start(tokens, words, span, basis), span[1])
        for _, basis, start, end, entry in found.values():
            at = tokens[end].end()
            year, how = self._year(sentence, at, record_year, year_basis)
            first = max(0, min(tokens[start].start() - 300, len(sentence) - SENTENCE_LIMIT))
            yield Mention(entry.id, entry.name, entry.role, entry.citation,
                          sentence[tokens[start].start():tokens[end].end()], basis, sentence[first:first + SENTENCE_LIMIT],
                          found_in, year, how, period(year), entry.uncertain is not None, entry.persecuted)

    @staticmethod
    def _longer_firm(tokens: list[Any], words: list[str], i: int, phrase: tuple[str, ...], entry: Entry) -> bool:
        """"Galerie Claude Bernard" is not Galerie Claude: a name goes on after the firm's."""
        after = i + len(phrase)
        return phrase[0] in ("galerie", "gallery") and after < len(words) and words[after] not in entry.cities \
            and tokens[after].group(0)[0].isupper() and not _gap(tokens, after - 1).strip()

    def _beside_a_variant(self, tokens: list[Any], words: list[str], i: int, phrase: tuple[str, ...], entry: Entry) -> bool:
        """Does the record rule out a form of a person's name? "J.P. de Boer" is not P. de Boer, "Mme P. de
        Boer" is not him either, and "Contini Bonacossi, B." is not Count Alessandro."""
        if phrase not in entry.variants:
            return False
        k = i
        while _initial_before(tokens, k) and not (words[k - 1] == "m" and len(words[k]) > 1):
            k -= 1
            if not self._fits(words[k], entry):
                return True
        while k > 0 and words[k - 1] in _PASSED:
            k -= 1
        if k > 0 and words[k - 1] in (_MEN if entry.woman else _WOMEN) and not _couple(tokens, words, k - 1):
            return True
        after = i + len(phrase)
        return after < len(words) and bool(set(",(") & set(_gap(tokens, after - 1))) and _is_initial(tokens, after) \
            and not self._fits(words[after], entry)

    @staticmethod
    def _start(tokens: list[Any], words: list[str], span: tuple[int, int], basis: str) -> int:
        i = span[0]
        if basis in ("forename", "initial"):
            while i > 0 and span[0] - i < FORENAME_REACH and not _is_title(words[i - 1]) \
                    and tokens[i - 1].group(0)[0].isupper():
                i -= 1
        return i

    @staticmethod
    def _surname_span(words: list[str], i: int, entry: Entry) -> Optional[tuple[int, int]]:
        """Where the whole surname sits, given where its key word was found."""
        offset = next(n for n, w in enumerate(entry.surname) if w == Matcher._head(entry.surname))
        start = i - offset
        if start < 0 or tuple(words[start:start + len(entry.surname)]) != entry.surname:
            return None
        return start, start + len(entry.surname) - 1

    @staticmethod
    def _fits(word: str, entry: Entry) -> Optional[str]:
        """forename, initial, or None when this word says nothing of the entry."""
        if word in entry.forenames:
            return "initial" if len(word) == 1 else "forename"
        if len(word) == 1 and any(f.startswith(word) for f in entry.forenames):
            return "initial"
        if any(len(f) == 1 and word.startswith(f) for f in entry.forenames):
            return "initial"  # the entry gives only an initial: "J Goudstikker" and "Jacques Goudstikker"
        return None

    @staticmethod
    def _is_first(word: str, entry: Entry) -> bool:
        """Does this word open the name? "A. Hofer" and "Andreas Hofer" are not Walter Andreas Hofer."""
        first = entry.forenames[0] if entry.forenames else ""
        return bool(first) and (first.startswith(word) or word.startswith(first))

    def _rest_fits(self, tokens: list[Any], words: list[str], at: int, entry: Entry) -> bool:
        """Do the names after the first, in list order, belong to the entry too? "Goldschmidt, A.B.H." """
        for k in range(at, min(at + FORENAME_REACH - 1, len(words))):
            if not _joined(tokens, k - 1) or not tokens[k].group(0)[0].isupper() \
                    or _is_title(words[k]) or words[k] in entry.cities:
                break
            if not self._fits(words[k], entry):
                return False
        return True

    def _support(self, tokens: list[Any], words: list[str], span: tuple[int, int], entry: Entry) -> str:
        start, end = span
        wrong_sex = _MEN if entry.woman else _WOMEN
        # just before: "Karl Haberstock", "K. Haberstock", "Dr. Hans Wendland", "Maria Dietrich"
        i, named, other, opening = start - 1, None, False, None
        while i >= 0 and start - i <= FORENAME_REACH:
            word, written = words[i], tokens[i].group(0)
            if _is_title(word) or word == "m" and opening and len(opening) > 1 or not written[0].isupper() or not _joined(tokens, i):
                break  # the M of "M. Gustav Cramer" is Monsieur
            basis = self._fits(word, entry)
            if basis:
                named = named if named == "forename" else basis
            else:
                other = True
            opening = word
            i -= 1
        k = i
        while k >= 0 and words[k] in _PASSED and not _is_initial(tokens, k):
            k -= 1
        if k >= 0 and (words[k] in wrong_sex and not (named and _couple(tokens, words, k)) or k < i and _initial_before(tokens, k + 1)):
            return "other_person"
        if i == start - 1 and i >= 0 and _lower_initial(tokens, words, i):
            return "surname_only"
        following = words[end + 1] if end + 1 < len(words) else ""
        if entry.generation and following in _GENERATIONS and _GENERATIONS[following] != entry.generation:
            return "other_person"
        if opening == "m" and start - i == 2:  # "M. Meller, Paris": Monsieur, or an initial. It proves nothing
            if not (named and self._is_first(opening, entry)):
                return "surname_only"
        elif named and not other and self._is_first(opening, entry):
            return "surname_only" if named == "initial" and not entry.city_counts else named
        elif named or other:
            return "other_person"
        # just after, in list order: "Haberstock, Karl"
        if end + 1 < len(words) and tokens[end].end() < tokens[end + 1].start():
            between = tokens[0].string[tokens[end].end():tokens[end + 1].start()]
            if "," in between and tokens[end + 1].group(0)[0].isupper():
                basis = self._fits(words[end + 1], entry)
                if basis and self._is_first(words[end + 1], entry):
                    return basis if self._rest_fits(tokens, words, end + 2, entry) else "other_person"
        if entry.city_counts:
            for token, word in zip(tokens[end + 1:end + 1 + CITY_REACH], words[end + 1:end + 1 + CITY_REACH]):
                if word in entry.cities and token.group(0)[0].isupper():
                    return "city"
                if word in wrong_sex or token.group(0)[0].isupper() and not _is_title(word):
                    break  # another name stands between: "Michel Manzi, Paris" is not Charles Michel
        return "surname_only"

    @staticmethod
    def _year(sentence: str, at: int, record_year: Optional[int],
              year_basis: str) -> tuple[Optional[int], Optional[str]]:
        if record_year is not None:
            return record_year, year_basis
        plain = _LIFE.sub(lambda m: " " * len(m.group(0)), sentence)
        years = [(m.start(), int(m.group(1))) for m in _YEAR.finditer(plain)
                 if not _NOT_A_YEAR_BEFORE.search(plain[:m.start()]) and not _NOT_A_YEAR_AFTER.match(plain[m.end():])]
        after = [y for pos, y in years if pos >= at]
        if after:
            return after[0], "sentence"
        return (years[-1][1], "sentence") if years else (None, None)
