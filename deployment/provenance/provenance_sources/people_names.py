"""Person and firm names: copied unchanged from Almagest PR 101 (branch mosaic/people, commit
65f820b9, deployment/mosaic/mosaic_linking/people/names.py), which is not merged. Standard library
only. The provenance deployment uses its parser and spelling folds. It does not use PR 101's
matcher, which scores proposals against authority data. Below is that file's own text.

Person and firm names: the normalisation rule ``name-norm-1`` and name comparisons.

``parse_name(verbatim)`` never changes the verbatim text; it returns a
``NameParts`` next to it, and every mention records ``normalised_by:
name-norm-1``. What the rule does, in order:

1. Editors' square brackets are removed, their content kept
   (``bracketed: true``). Getty uses them for added text.
2. Unicode is decomposed and accents dropped (``Böhler`` -> ``bohler``,
   ``François`` -> ``francois``), ``ß`` -> ``ss``, lower case; punctuation
   becomes a space, except ``&``.
3. Firm words (``& Co.``, ``et Cie``, ``Gebr.``, ``Söhne``, ``Galerie``,
   ``Kunsthandlung``, ``Ltd`` ...) make the name an ``organisation``
   (``kind_basis: firm-word``) and are removed from the core tokens.
4. Titles and honorifics (``Mrs``, ``Mme``, ``Herr``, ``Dr``, ``Baron``,
   ``Graf`` ...) are removed and kept in ``honorifics``.
5. A trailing art-market city after a firm ("Goupil & Co. Paris") becomes
   ``place_from_name`` and leaves the core.
6. Order: with a comma, the part before it is the surname ("Petit,
   François", the Getty authority form); without one, the last token is,
   with its particles (``van``, ``von``, ``de`` ...). One-letter tokens are
   initials.
7. ``abbreviation``: the verbatim name is a run of 2-4 capitals without
   spaces or vowels pattern ("SMV", "JAR", "HF"); Knoedler's clerks wrote
   regular clients that way.

Keys used for blocking and comparison (rule ``fold-1``):

* ``surname_key``: the surname tokens joined, without particles;
* ``fold``: ``ae/oe/ue`` -> ``a/o/u``, ``ph`` -> ``f``, ``th`` -> ``t``,
  ``ck``/``c``/``q`` -> ``k``, ``y`` -> ``i``, ``dt`` -> ``t``, doubled
  letters collapsed (``Böhler``/``Boehler``, ``Hollender``/``Hollaender``);
* ``skeleton``: the first letter and the remaining consonants of the fold
  ("Hollender" and "Hollander" -> ``hlndr``).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

RULE = "name-norm-1"
FOLD_RULE = "fold-1"

FIRM_WORDS = frozenset("""
co cie company compagnie comp ltd limited inc incorporated gallery galleries galerie galerien gal kunsthandlung
kunsthandel kunsthaus kunstsalon kunstauktionshaus auktionshaus auktionshauser versteigerer versteigerungshaus
versteigerung sons son sohne sohn freres frere brothers bros gebr gebruder gebrueder nachf nachfolger gmbh ag kg
sa sarl corp corporation fine art arts antiques antiquitaten antiquariat verlag editions maison firma firm
associates trust museum musee museo institute institut society verein foundation stiftung bank library college
university academy akademie collection sammlung salon studio studios hotel drouot auction auctions
""".split())
#: Words that make a name a firm only when they stand next to "&" or "and".
JOINT_WORDS = frozenset({"co", "cie", "sons", "son", "brothers", "bros", "company", "comp", "nephew", "nephews"})
HONORIFICS = frozenset("""
mr mrs mme madame mlle mademoiselle monsieur messrs messieurs miss ms herr herrn frau fraulein frl dr doctor prof
professor sir dame lady lord baron baronne baroness baronin count countess comte comtesse conte contessa graf grafin
freiherr freifrau furst furstin prince princess prinz prinzessin duke duchess duc duchesse marquis marquise marchese
vicomte viscount viscountess rev reverend hon honourable honorable capt captain col colonel gen general major
jr junior sr senior esq ritter edler mmes mlles sig signor signora don dona heirs heir erben estate succession
nachlass widow witwe veuve vve wwe
""".split())
PARTICLES = frozenset("van von de du des della di da der den le la ten ter zu zur vom".split())
CITIES = frozenset("""
paris london new_york berlin munchen munich wien vienna amsterdam haag hague den_haag the_hague bruxelles brussels
koln cologne frankfurt dresden leipzig hamburg zurich luzern lucerne basel bern rome roma firenze florence milano
milan madrid boston chicago philadelphia baltimore washington montreal glasgow edinburgh manchester liverpool
stuttgart dusseldorf mannheim karlsruhe nurnberg nuremberg breslau budapest prag prague stockholm kopenhagen
copenhagen oslo st_petersburg moskau moscow
""".split())
_PUNCT = re.compile(r"[^\w&\s-]", re.UNICODE)
_APOSTROPHE = re.compile(r"['’`´](?:s\b)?")
_ABBREVIATION = re.compile(r"^[A-Z]{2,4}$")
_SPACES = re.compile(r"\s+")
#: Names that name nobody in particular: never resolved (``placeholder: true``).
PLACEHOLDER = re.compile(
    r"^\W*(?:an?\s+)?(?:anonym\w*|unknown|unidentified|unbekannt\w*|inconnu\w*|private\s+(?:collection|collector|"
    r"owner)|privatbesitz|privatsammlung|art\s+market|kunsthandel|various|divers|new|n/a|none|sold|vendu|verkauft|"
    r"\?+)\b(?:\s+(?:artist|painter|maler|seller|buyer|owner|collector|dealer|school))?\W*$", re.I)


@dataclass(frozen=True)
class NameParts:
    """The parsed form of one verbatim name (rule ``name-norm-1``)."""

    verbatim: str
    normalised: str
    tokens: tuple[str, ...]
    surname: tuple[str, ...]
    forenames: tuple[str, ...]
    kind: str = "unknown"                 # person | organisation | unknown
    kind_basis: str | None = None
    honorifics: tuple[str, ...] = ()
    place_from_name: str | None = None
    abbreviation: str | None = None
    bracketed: bool = False
    core_tokens: tuple[str, ...] = field(default=())
    placeholder: bool = False

    @property
    def surname_key(self) -> str:
        key = "".join(t for t in self.surname if t not in PARTICLES) or "".join(self.surname)
        return key.replace("-", "")

    @property
    def initials(self) -> tuple[str, ...]:
        return tuple(t[0] for t in self.forenames if t)

    @property
    def full_forenames(self) -> tuple[str, ...]:
        return tuple(t for t in self.forenames if len(t) > 1)

    def keys(self) -> set[str]:
        """Blocking keys: folded surname and skeleton, plus every core token
        of a firm (``Boussod, Valadon et Cie`` is found by either name)."""
        out: set[str] = set()
        heads = [self.surname_key]
        heads += [part for t in self.surname if "-" in t for part in t.split("-")]
        if self.kind == "organisation":
            heads += [p for t in self.core_tokens for p in t.split("-") if len(p) >= 3 and p not in PARTICLES]
        elif len(self.core_tokens) >= 2 and "," not in self.verbatim:
            heads.append(self.core_tokens[-2] + self.core_tokens[-1])  # "Durand Ruel" ~ "Durand-Ruel"
        for head in heads:
            if len(head) >= 2:
                out.add("f:" + fold(head))
                out.add("s:" + skeleton(head))
        if self.abbreviation:
            out.add("a:" + self.abbreviation.lower())
        initials = "".join(self.initials) + (self.surname_key[:1] if self.surname_key else "")
        if len(initials) >= 2 and not self.full_forenames:
            out.add("a:" + initials)
        return out


def strip_accents(text: str) -> str:
    text = text.replace("ß", "ss").replace("ẞ", "SS").replace("Æ", "AE").replace("æ", "ae")
    text = text.replace("Ø", "O").replace("ø", "o").replace("Œ", "OE").replace("œ", "oe").replace("ł", "l")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


_FOLDS = (("sch", "s"), ("ae", "a"), ("oe", "o"), ("ue", "u"), ("ph", "f"), ("th", "t"), ("ck", "k"), ("dt", "t"),
          ("c", "k"), ("q", "k"), ("y", "i"), ("z", "s"), ("w", "v"))


def fold(text: str) -> str:
    """Rule ``fold-1``: spelling variants of German, French and English names."""
    out = re.sub(r"[^a-z]", "", strip_accents(text).lower())
    for a, b in _FOLDS:
        out = out.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", out)


def skeleton(text: str) -> str:
    folded = fold(text)
    if not folded:
        return ""
    return folded[0] + re.sub(r"[aeiouh]", "", folded[1:])


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def parse_name(verbatim: str | None) -> NameParts | None:
    """Parse a verbatim name; ``None`` for an empty one."""
    text = _SPACES.sub(" ", (verbatim or "").strip())
    if not text:
        return None
    bracketed = "[" in text or "]" in text
    stripped = text.replace("[", " ").replace("]", " ").replace("?", " ")
    place = None
    # "Van Dam à Rotterdam": the place after "à" leaves the name.
    if (at := re.search(r"\s+(?:à|a)\s+([A-ZÀ-Ý][\w'-]+(?:\s+[A-Z][\w'-]+)?)\s*$", stripped)):
        place = strip_accents(at.group(1)).lower()
        stripped = stripped[:at.start()]
    # Parentheses holding an address ("Dr. S. (Berlin W 15, Kaiserallee 208)") leave the name.
    stripped = re.sub(r"\([^()]*\d[^()]*\)", " ", stripped)
    # The Getty sales authority form "Creutzer (Anton)" is "Creutzer, Anton".
    if (paren := re.fullmatch(r"\s*([^,()]+?)\s*\(([^()\d]+)\)\s*", stripped)):
        inner = strip_accents(paren.group(2)).lower().strip()
        if inner.replace(" ", "_") in CITIES:
            place = place or inner
            stripped = paren.group(1)
        else:
            stripped = f"{paren.group(1)}, {paren.group(2)}"
    abbreviation = stripped.strip(" .") if _ABBREVIATION.match(stripped.strip(" .")) else None
    plain = _APOSTROPHE.sub("", strip_accents(stripped).lower())
    plain = re.sub(r"\s*-\s*", "-", plain).strip("-")
    comma = plain.find(",")
    has_comma = comma > 0
    plain = re.sub(r"\bet\s+(?=c(?:ie|o)\b)", "& ", plain)
    words = [w for w in _SPACES.split(_PUNCT.sub(" ", plain.replace("&", " & "))) if w]
    tokens = tuple(words)
    firm = False
    kind_basis = None
    for i, w in enumerate(words):
        joined_to_previous = i > 0 and words[i - 1] in ("&", "and", "und", "et")
        if w in FIRM_WORDS and (w not in JOINT_WORDS or joined_to_previous or (w in ("co", "cie") and i == len(words) - 1
                                                                               and i > 0)):
            firm, kind_basis = True, "firm-word"
            break
    if not firm and "&" in words[1:-1]:
        firm, kind_basis = True, "ampersand"
    honorifics = tuple(w for w in words if w in HONORIFICS)
    core = [w for w in words if w not in HONORIFICS and w != "&" and w not in ("and", "und", "et")]
    if firm:
        core = [w for w in core if w not in FIRM_WORDS]
    joined = " ".join(core)
    for city in sorted(CITIES, key=len, reverse=True):
        c = city.replace("_", " ")
        # A trailing city leaves a firm's name, or a person's when two name words remain.
        if place is None and joined.endswith(" " + c) and len(core) - len(c.split()) >= (1 if firm else 2):
            place = c
            core = core[:len(core) - len(c.split())]
            break
    if not core:
        core = [w for w in words if w != "&"] or list(words)
    if has_comma:
        before = [w for w in _SPACES.split(_PUNCT.sub(" ", plain[:plain.find(",")].replace("&", " ")))
                  if w and w not in HONORIFICS and w not in FIRM_WORDS and w != "&"]
        surname = tuple(before) or tuple(core[:1])
        rest = [w for w in core if w not in surname]
        forenames = tuple(w for w in rest if w not in PARTICLES)
    elif abbreviation and not firm:
        surname = ()
        forenames = ()
    else:
        last = len(core) - 1
        start = last
        while start > 0 and core[start - 1] in PARTICLES:
            start -= 1
        surname = tuple(core[start:])
        forenames = tuple(w for w in core[:start] if w not in PARTICLES)
    if firm:
        kind = "organisation"
    elif honorifics and any(h not in ("heirs", "heir", "erben", "estate", "succession", "nachlass") for h in honorifics):
        kind, kind_basis = "person", "honorific"
    elif any(len(f) > 1 for f in forenames):
        kind, kind_basis = "person", "forename"
    else:
        kind = "unknown"
    return NameParts(verbatim=text, normalised=" ".join(core), tokens=tokens, surname=surname, forenames=forenames,
                     kind=kind, kind_basis=kind_basis, honorifics=honorifics, place_from_name=place,
                     abbreviation=abbreviation, bracketed=bracketed, core_tokens=tuple(core),
                     placeholder=bool(PLACEHOLDER.search(text)))


# ---------------------------------------------------------------- comparisons

#: Common forename equivalences across English, French and German.
_FORENAME_GROUPS = (
    {"john", "jean", "johann", "johannes", "hans", "jan", "giovanni", "juan", "johan"},
    {"william", "wilhelm", "guillaume", "willem", "guglielmo"},
    {"henry", "henri", "heinrich", "hendrik", "enrico", "enrique", "harry"},
    {"charles", "karl", "carl", "carlo", "carlos"},
    {"louis", "ludwig", "lewis", "luigi", "lodewijk", "luis"},
    {"joseph", "josef", "giuseppe", "jose"},
    {"james", "jacques", "jakob", "jacob", "giacomo", "jaime", "jacobus"},
    {"peter", "pierre", "pieter", "pietro", "pedro"},
    {"paul", "paolo", "pablo"},
    {"francis", "francois", "franz", "francesco", "frans", "francisco", "frank"},
    {"george", "georges", "georg", "giorgio", "jorge"},
    {"frederick", "frederic", "friedrich", "fritz", "federico", "frederik"},
    {"anthony", "antoine", "anton", "antonio", "antonius"},
    {"michael", "michel", "michele", "miguel"},
    {"edward", "edouard", "eduard", "edoardo", "eduardo"},
    {"stephen", "etienne", "stefan", "stephan", "stefano", "esteban"},
    {"matthew", "mathieu", "matthias", "matteo", "mattheus"},
    {"nicholas", "nicolas", "nikolaus", "niccolo", "nicola", "klaus"},
    {"andrew", "andre", "andreas", "andrea", "andres"},
    {"robert", "roberto", "rupert"},
    {"albert", "alberto", "albrecht"},
    {"leonard", "leonhard", "leonardo"},
    {"martin", "martino"},
    {"thomas", "tommaso", "tomas"},
    {"alexander", "alexandre", "alessandro", "alejandro"},
)
_FORENAME_CANON = {name: min(group) for group in _FORENAME_GROUPS for name in group}


def same_forename(a: str, b: str) -> bool:
    if fold(a) == fold(b):
        return True
    return _FORENAME_CANON.get(a, a) == _FORENAME_CANON.get(b, b) and a in _FORENAME_CANON


def forename_relation(a: NameParts, b: NameParts) -> str:
    """``agrees`` (a full forename shared), ``initial`` (only initials
    compatible), ``contradicts`` or ``unknown`` (one side has none)."""
    fa, fb = a.forenames, b.forenames
    if not fa or not fb:
        return "unknown"
    full_a, full_b = a.full_forenames, b.full_forenames
    if full_a and full_b:
        if any(same_forename(x, y) for x in full_a for y in full_b):
            return "agrees"
        if fold(full_a[0])[:1] != fold(full_b[0])[:1] and not any(
                _FORENAME_CANON.get(x) and _FORENAME_CANON.get(x) == _FORENAME_CANON.get(y)
                for x in full_a for y in full_b):
            return "contradicts"
        # Same initial, different spelling ("Wm" / "William"): compatible.
        return "initial"
    ia, ib = a.initials, b.initials
    if ia and ib:
        first_ok = ia[0] == ib[0] or any(_FORENAME_CANON.get(x) and _FORENAME_CANON.get(x) == _FORENAME_CANON.get(y)
                                         for x in a.forenames for y in b.forenames)
        return "initial" if first_ok else "contradicts"
    return "unknown"


def abbreviation_fits(abbreviation: str, other: NameParts) -> bool:
    """Do the capitals of an abbreviation ("SMV", "JAR") fit a full name?

    Either they are the initials of the name in order (J.A.R. -> John A.
    Rich...), or they are the surname's first letter followed by letters
    that occur in it in order ("SMV" in "Somerville").
    """
    letters = abbreviation.lower()
    initials = "".join(other.initials) + (other.surname_key[:1] if other.surname_key else "")
    if letters == initials or (len(letters) >= 2 and letters == initials[-len(letters):]):
        return True
    surname = re.sub(r"[^a-z]", "", other.surname_key)
    if not surname or surname[0] != letters[0]:
        return False
    position = 1
    for char in letters[1:]:
        position = surname.find(char, position)
        if position < 0:
            return False
        position += 1
    return True
