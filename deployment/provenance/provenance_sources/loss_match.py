"""Does an MNR notice or a museum record plausibly match an entry of the French loss list?

The outcome is a lead for a person to read. A loss-list entry is a claim by whoever reported the
loss, and a match says nothing about who owned the work. No model is asked.

The rule:

* Artist: the family names must agree, exactly or by one letter when the name has six letters or
  more, because the list is a machine reading. When both sides give forenames, their first letters
  must agree. A record with no named artist, or with no title words, cannot be checked. A school,
  "Anonyme" or a "Master of" name is not a named artist.
* Size: when both sides state one, both sides must fit within 5 cm or 10%, in either order. A
  stated size that does not fit rules the entry out.
* Title: at least one uncommon word in common, because common subject words ("portrait", "paysage")
  matched the wrong works. Then one of four routes: two words in common that cover at least 60% of
  the shorter title; two uncommon words; sizes within 2 cm on each side; or a one-word title with
  a size that agrees. Title words may differ by one letter from six letters on. Words about a
  frame, a support or a technique do not count.
* Titles outside French go through a short word list, so "Portrait of a Young Woman" can meet
  "Portrait de jeune femme". That is weaker evidence, so it always needs the size to agree.
* A record that a museum acquired before 1939 is not compared, and gives no match: it was already in
  a museum when the losses began.

A first rule read 0 of 30 true. This is the run card's one tightening, and it read 2 of 30, so the
check stays a draft, off by default. See the evidence under pact/changes/provenance-loss-lists/.

Only entries that are paintings or drawings, from volumes that do not repeat another, are read.
Standard library only: no database, no network and no model.
"""
from __future__ import annotations

import collections
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Iterator, Mapping, Optional

from .rbs_entries import CLAIM_LABEL

PATTERN = "loss-match-2"
TOLERANCE_CM, TOLERANCE_SHARE = 5.0, 0.1
#: Sizes this close let one uncommon word do.
CLOSE_CM = 2.0
MIN_SHARED, MIN_COVER = 2, 0.6
MAX_CANDIDATES = 5
#: A work a museum acquired before this year was already in a museum when the losses began.
FIRST_LOSS_YEAR = 1939
#: A family name this long may differ by one letter: the list is a machine reading.
FUZZY_FROM = 6
FRENCH_RECORDS = ("notice", "joconde")
_LATIN = str.maketrans("АВЕКМНОРСТУХаеорсухіІЅЈ", "ABEKMHOPCTYXaeopcyxiISJ")
_PARTICLES = frozenset("de du des la le les van vander der den von di da del della dello ter ten d l y e af".split())
_NOT_ARTIST = re.compile(
    r"anonym|inconnu|unknown|ukendt|onbekend|[eé]cole\b|^\s*[eé]c\.|\bschool\b|\bm(?:a[iî]|ae)tre\b|\bmaster\b|\bmeester\b|^\s*$", re.I)
_BRACKETS = re.compile(r"[(\[][^)\]]*[)\]]")
_TITLE_BEFORE_NAME = re.compile(r"\b(?:attribu[ée]e?\s+à|attributed to|after|circle of|follower of|workshop of|style of|manner of|"
                                r"studio of|school of|copy after|imitator of|d'après|toegeschreven aan|tilskrevet)\b", re.I)
_DIT = re.compile(r"\b(?:dit|dite|called|genannt|gen\.)\b.*$", re.I)
_ROMAN = frozenset("i ii iii iv v".split())
#: Names known by one name, or by two: each spelling -> the one this reader uses.
_ALIASES = {"rembrandt": "rembrandt", "titien": "titien", "titian": "titien", "tiziano": "titien", "vecellio": "titien",
            "raphael": "raphael", "raffaello": "raphael", "sanzio": "raphael", "veronese": "veronese", "caliari": "veronese",
            "tintoret": "tintoret", "tintoretto": "tintoret", "robusti": "tintoret", "canaletto": "canaletto", "canal": "canaletto"}
_STOP = frozenset("""a au aux avec ce ces chez dans de des du elle en et il la le les leur l d un une sur sous par pour que qui se sa
son ses the of an and in on at with by from to or his her their""".split())
#: Words about the object, the frame or the writing of the entry, not the subject.
_NOT_SUBJECT = frozenset("""cadre cadres bois dore doree dores dorees sculpte sculptee signe signee signes date datee toile
toiles panneau panneaux huile pastel pastels aquarelle aquarelles dessin dessins sanguine gouache gouaches crayon plume encre
fusain peinture peintures tableau tableaux photo photos ovale ovales rond ronde copie esquisse ancien ancienne verre baguette
grand grande grands grandes petit petite petits petites deux trois quatre cinq six sept huit neuf dix douze paire pendant pendants
piece pieces epoque style vers environ env cm monogramme marque sans titre noir noire""".split())
#: Common subject words. A title made only of these says little by itself.
_COMMON = frozenset("""portrait paysage femme homme jeune enfant tete nature morte vue scene fleur fruit bouquet vase marine etude
vierge christ saint sainte fille garcon vieille vieillard dame personnage groupe interieur riviere arbre maison village route
foret bois mer port bateau cheval cavalier chasse sujet composition buste profil mere famille rue pont moulin ferme eglise
jardin champ lac coin bord""".split())
#: A short word list, for titles outside French. English, Dutch, German and Danish.
_WORD_LIST = {
    "portrait": "portrait", "portret": "portrait", "bildnis": "portrait", "landscape": "paysage", "landschap": "paysage",
    "landschaft": "paysage", "landskab": "paysage", "woman": "femme", "lady": "dame", "vrouw": "femme", "frau": "femme",
    "kvinde": "femme", "man": "homme", "mann": "homme", "mand": "homme", "young": "jeune", "jonge": "jeune", "jung": "jeune",
    "junge": "jeune", "ung": "jeune", "unge": "jeune", "old": "vieux", "oude": "vieux", "child": "enfant", "children": "enfant",
    "kind": "enfant", "kinderen": "enfant", "kinder": "enfant", "barn": "enfant", "girl": "fille", "meisje": "fille",
    "madchen": "fille", "pige": "fille", "boy": "garcon", "jongen": "garcon", "knabe": "garcon", "dreng": "garcon",
    "head": "tete", "hoofd": "tete", "kopf": "tete", "hoved": "tete", "still": "nature", "life": "morte", "stilleven": "nature morte",
    "stilleben": "nature morte", "opstilling": "nature morte", "flower": "fleur", "flowers": "fleur", "bloemen": "fleur",
    "blumen": "fleur", "blomster": "fleur", "fruit": "fruit", "vruchten": "fruit", "fruchte": "fruit", "frugt": "fruit",
    "view": "vue", "gezicht": "vue", "ansicht": "vue", "udsigt": "vue", "virgin": "vierge", "madonna": "vierge", "maria": "vierge",
    "mary": "vierge", "child jesus": "enfant", "saint": "saint", "heilige": "saint", "hellige": "saint", "sankt": "saint",
    "holy": "sainte", "family": "famille", "familie": "famille", "famille": "famille", "christ": "christ", "christus": "christ",
    "kristus": "christ", "crucifixion": "crucifixion", "kruisiging": "crucifixion", "kreuzigung": "crucifixion",
    "adoration": "adoration", "aanbidding": "adoration", "anbetung": "adoration", "magi": "mages", "kings": "mages",
    "shepherds": "bergers", "herders": "bergers", "hirten": "bergers", "river": "riviere", "rivier": "riviere", "fluss": "riviere",
    "sea": "mer", "zee": "mer", "meer": "mer", "hav": "mer", "ship": "bateau", "ships": "bateau", "boat": "bateau", "boats": "bateau",
    "schip": "bateau", "schepen": "bateau", "schiff": "bateau", "skib": "bateau", "harbour": "port", "harbor": "port", "haven": "port",
    "hafen": "port", "havn": "port", "winter": "hiver", "vinter": "hiver", "summer": "ete", "zomer": "ete", "sommer": "ete",
    "forest": "foret", "wood": "foret", "bos": "foret", "wald": "foret", "skov": "foret", "tree": "arbre", "trees": "arbre",
    "bomen": "arbre", "village": "village", "dorp": "village", "dorf": "village", "landsby": "village", "church": "eglise",
    "kerk": "eglise", "kirche": "eglise", "kirke": "eglise", "house": "maison", "huis": "maison", "haus": "maison", "hus": "maison",
    "mill": "moulin", "molen": "moulin", "muhle": "moulin", "molle": "moulin", "bridge": "pont", "brug": "pont", "brucke": "pont",
    "bro": "pont", "horse": "cheval", "horses": "cheval", "paard": "cheval", "pferd": "cheval", "hest": "cheval", "hunt": "chasse",
    "hunting": "chasse", "jacht": "chasse", "jagd": "chasse", "jagt": "chasse", "peasant": "paysan", "peasants": "paysan",
    "boer": "paysan", "bauer": "paysan", "bonde": "paysan", "interior": "interieur", "interieur": "interieur", "garden": "jardin",
    "tuin": "jardin", "garten": "jardin", "have": "jardin", "self": "lui-meme", "zelfportret": "portrait artiste",
    "selbstbildnis": "portrait artiste", "selvportraet": "portrait artiste", "self-portrait": "portrait artiste", "artist": "artiste"}


def fold(text: str) -> str:
    """Latin letters for the machine reading's Cyrillic ones, lower case, no accents."""
    decomposed = unicodedata.normalize("NFKD", text.translate(_LATIN))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().replace("œ", "oe").replace("æ", "ae")


@dataclass(frozen=True)
class Name:
    keys: frozenset[str]
    initials: frozenset[str]


def read_name(text: str) -> Optional[Name]:
    """A person's family name and the first letters of the forenames. None for no named person."""
    if _NOT_ARTIST.search(text):
        return None
    text = _BRACKETS.sub(" ", text)
    text = _TITLE_BEFORE_NAME.sub(" ", text)
    text = _DIT.sub(" ", text)
    text = re.sub(r"\s*-\s*", "-", text)
    family: list[str]
    given: list[str]
    if "," in text:
        head, tail = text.split(",", 1)
        family, given = _tokens(head), _tokens(tail)
    else:
        tokens = _tokens(text)
        capitals = [t for t in tokens if len(t) >= 2 and t.isupper() and t.casefold() not in _ROMAN]
        if capitals:
            family, given = capitals, [t for t in tokens if t not in capitals]
        else:
            at = len(tokens) - 1
            while at > 0 and fold(tokens[at - 1]) in _PARTICLES:
                at -= 1
            family, given = tokens[at:], tokens[:at]
    words = [w for t in family for w in _spaced(t)]
    plain = [w for w in words if w not in _PARTICLES]
    if not plain:
        return None
    keys = {"".join(plain), "".join(words), plain[-1]}
    all_words = [w for t in (*family, *given) for w in _spaced(t)]
    keys |= {_ALIASES[w] for w in all_words if w in _ALIASES}
    keys = {k for k in keys if len(k) >= 3}
    first = [fold(t)[0] for t in given if fold(t) not in _PARTICLES and fold(t) not in _ROMAN and fold(t)[:1].isalpha()]
    return Name(frozenset(keys), frozenset(first)) if keys else None


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", text.translate(_LATIN))


def _spaced(token: str) -> list[str]:
    return re.findall(r"[a-z]+", fold(token))


def names_agree(a: Name, b: Name) -> Optional[str]:
    """How two names agree: ``exact`` or ``one_letter``, or None."""
    if a.initials and b.initials and not a.initials & b.initials:
        return None
    if a.keys & b.keys:
        return "exact"
    for x in a.keys:
        for y in b.keys:
            if x[0] == y[0] and min(len(x), len(y)) >= FUZZY_FROM and _one_letter(x, y):
                return "one_letter"
    return None


def _one_letter(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = j = errors = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
            continue
        errors += 1
        if errors > 1:
            return False
        if len(a) == len(b):
            i += 1
        j += 1
    return errors + (len(b) - j) + (len(a) - i) <= 1


def _single(word: str) -> str:
    return word[:-1] if len(word) > 3 and word[-1] in "sx" else word


def title_words(title: str, french: bool) -> frozenset[str]:
    """The words of a title that name a subject, each in its plain form."""
    out: set[str] = set()
    for word in re.findall(r"[a-z]{3,}", fold(title)):
        word = word if french else _WORD_LIST.get(word, word)
        for part in word.split():
            if part in _STOP or part in _NOT_SUBJECT:
                continue
            part = _single(part)
            if part not in _STOP and part not in _NOT_SUBJECT:
                out.add(part)
    return frozenset(out)


def sizes_fit(a: tuple[float, float], b: tuple[float, float]) -> bool:
    left, right = sorted(a), sorted(b)
    return all(abs(x - y) <= max(TOLERANCE_CM, TOLERANCE_SHARE * max(x, y)) for x, y in zip(left, right))


def sizes_close(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return all(abs(x - y) <= CLOSE_CM for x, y in zip(sorted(a), sorted(b)))


def shared_words(a: frozenset[str], b: frozenset[str]) -> frozenset[str]:
    """The words of ``a`` found in ``b``, exactly or, from six letters on, by one letter."""
    return frozenset(w for w in a if w in b or (len(w) >= FUZZY_FROM and any(
        x[0] == w[0] and len(x) >= FUZZY_FROM and _one_letter(w, x) for x in b)))


def notice_size(text: Optional[str]) -> Optional[tuple[float, float]]:
    """Height and width from a notice, as "H. 0,54 ; La. 0,40 m." Two sets of sides give None."""
    if not text or len(re.findall(r"\bH\.", text)) != 1:
        return None
    high, wide = re.search(r"\bH\.\s*(\d+(?:[.,]\d+)?)", text), re.search(r"\bLa\.\s*(\d+(?:[.,]\d+)?)", text)
    if high is None or wide is None:
        return None
    scale = 100.0 if re.search(r"\bm\b\.?\s*$", text.strip()) else 1.0 if re.search(r"\bcm\b", text) else 0.0
    if not scale:
        return None
    return float(high.group(1).replace(",", ".")) * scale, float(wide.group(1).replace(",", ".")) * scale


def _number(text: Any) -> Optional[float]:
    try:
        value = float(str(text).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def entry_size(entry: Mapping[str, Any]) -> Optional[tuple[float, float]]:
    first, second = _number(entry.get("size_first_cm")), _number(entry.get("size_second_cm"))
    return (first, second) if first and second else None


@dataclass
class Subject:
    kind: str
    ref: str
    artists: list[str]
    title: Optional[str]
    size: Optional[tuple[float, float]]
    french: bool
    size_verbatim: Optional[str] = None
    acquired: Optional[int] = None


def subjects_of(versions: Iterable[Any]) -> Iterator[Subject]:
    """MNR notices and museum paintings, from the versions already read."""
    for version in versions:
        for value in version.values:
            data = value.payload
            if value.name == "french_notice" and data.get("collection") == "mnr":
                artist = data.get("artist_verbatim")
                title = None if data.get("title") == data["ref"] else data.get("title")  # a blank title falls back to the ref
                yield Subject("notice", str(data["ref"]), [str(artist)] if artist else [], title,
                              notice_size(data.get("dimensions_verbatim")), True, data.get("dimensions_verbatim"))
            elif value.name == "museum_painting":
                museum = version.entity.split(":")[1]
                try:
                    names = json.loads(data.get("artist_names") or "[]")
                except ValueError:
                    names = []
                high, wide = _number(data.get("height_cm")), _number(data.get("width_cm"))
                title = data.get("title")
                blank_title = title == data.get("object_id")  # a blank title falls back to the object id
                yield Subject("museum", version.entity.split(":", 1)[1], [str(n) for n in names], None if blank_title else title,
                              (high, wide) if high and wide else None, museum in FRENCH_RECORDS, data.get("dimensions_verbatim"),
                              data.get("acquisition_year"))


@dataclass
class Listed:
    entry: Mapping[str, Any]
    name: Name
    words: frozenset[str]
    size: Optional[tuple[float, float]]


class Index:
    """The entries a record can meet, by the first letter of each family name."""

    def __init__(self, entries: Iterable[Mapping[str, Any]], counts: collections.Counter) -> None:
        self.by_letter: dict[str, dict[str, list[Listed]]] = collections.defaultdict(lambda: collections.defaultdict(list))
        for entry in entries:
            if entry.get("repeat_of") or entry.get("category") != "painting_or_drawing":
                continue
            counts["loss_entries_painting_or_drawing"] += 1
            artist = entry.get("artist_verbatim") or entry.get("artist_carried")
            title = entry.get("title_verbatim")
            if not artist or not title:
                counts["loss_entries_no_artist_or_title"] += 1
                continue
            name = read_name(str(artist))
            words = title_words(str(title), True)
            if name is None or not words:
                counts["loss_entries_no_name_or_title_words"] += 1
                continue
            counts["loss_entries_comparable"] += 1
            listed = Listed(entry, name, words, entry_size(entry))
            for key in name.keys:
                self.by_letter[key[0]][key].append(listed)

    def nearby(self, name: Name) -> Iterator[Listed]:
        seen: set[int] = set()
        for key in name.keys:
            for other, found in self.by_letter.get(key[0], {}).items():
                if other == key or (min(len(other), len(key)) >= FUZZY_FROM and _one_letter(other, key)):
                    for listed in found:
                        if id(listed) not in seen:
                            seen.add(id(listed))
                            yield listed


def compare(subject: Subject, words: frozenset[str], name: Name, listed: Listed) -> Optional[dict[str, Any]]:
    """The agreement of a record and an entry, by the rule above, or None."""
    how = names_agree(name, listed.name)
    if how is None:
        return None
    size = "not_compared"
    close = False
    if subject.size and listed.size:
        if not sizes_fit(subject.size, listed.size):
            return None
        size = "agrees"
        close = sizes_close(subject.size, listed.size)
    shared = shared_words(words, listed.words)
    distinct = shared - _COMMON
    if not distinct:
        return None
    shorter = min(len(words), len(listed.words))
    covered = len(shared) >= MIN_SHARED and len(shared) / shorter >= MIN_COVER
    if not (covered or len(distinct) >= MIN_SHARED or close or (shorter == 1 and size == "agrees")):
        return None
    if not subject.french and size != "agrees":
        return None
    return {"artist_basis": how, "shared_words": sorted(shared), "distinct_words": len(distinct), "size": size}


def _candidate(i: int, listed: Listed, agreement: Mapping[str, Any]) -> dict[str, Any]:
    entry = listed.entry
    return {k: v for k, v in {
        "candidate_no": str(i), "entry_ref": entry["ref"], "volume": entry["volume"], "pdf_page": str(entry["pdf_page"]),
        "number": entry["number"], "file_number": entry.get("file_number"),
        "artist_listed": entry.get("artist_verbatim") or entry.get("artist_carried"), "artist_basis_entry": entry.get("artist_basis"),
        "artist_agreement": agreement["artist_basis"], "title_listed": entry["title_verbatim"], "size_listed": entry.get("size_verbatim"),
        "size_agreement": agreement["size"], "reporter_listed": entry.get("reporter_verbatim"), "shared_words": json.dumps(agreement["shared_words"], ensure_ascii=False),
        "distinct_words": str(agreement["distinct_words"]), "parse_confidence": entry.get("parse_confidence"),
        "claim_label": CLAIM_LABEL, "pattern": PATTERN}.items() if v is not None}


def check(subject: Subject, index: Index) -> dict[str, Any]:
    """One record's result: why it cannot be checked, or its candidates, the strongest first."""
    names = [n for n in (read_name(a) for a in subject.artists) if n is not None]
    words = title_words(subject.title or "", subject.french)
    out: dict[str, Any] = {"subject": subject, "why_not": None, "candidates": [], "held_before_war": False}
    if not names:
        return out | {"why_not": "no named artist"}
    if not words:
        return out | {"why_not": "no title words"}
    if subject.acquired is not None and int(subject.acquired) < FIRST_LOSS_YEAR:
        return out | {"held_before_war": True}
    found: dict[int, tuple[Listed, dict[str, Any]]] = {}
    for name in names:
        for listed in index.nearby(name):
            agreement = compare(subject, words, name, listed)
            if agreement is not None:
                found[id(listed)] = (listed, agreement)
    ranked = sorted(found.values(), key=lambda p: (p[1]["size"] != "agrees", -p[1]["distinct_words"], -len(p[1]["shared_words"]), p[0].entry["ref"]))
    return out | {"candidates": ranked}


def check_payload(result: Mapping[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    subject: Subject = result["subject"]
    kept = result["candidates"][:MAX_CANDIDATES]
    record = {k: v for k, v in {
        "ref": subject.ref, "record_kind": subject.kind, "can_check": result["why_not"] is None, "why_not": result["why_not"],
        "held_before_war": result["held_before_war"],
        "artist_read": json.dumps(subject.artists, ensure_ascii=False), "title_read": subject.title, "size_read": subject.size_verbatim,
        "candidates_found": str(len(result["candidates"])), "pattern": PATTERN}.items() if v is not None}
    values = [("record", "loss_match_record", record)]
    values += [(f"c{i}", "loss_candidate", _candidate(i, listed, agreement)) for i, (listed, agreement) in enumerate(kept)]
    return values
