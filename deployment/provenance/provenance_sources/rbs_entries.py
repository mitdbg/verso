"""Read the Répertoire des biens spoliés into entries, from the saved text layer of its volumes.

The Répertoire is France's published list of goods reported lost in 1939-1945. An entry is a claim
by whoever reported it. It says what the claimant reported, not who owned a work or where it went.

The text layer is a machine reading of print, so this reader never repairs it. Each entry keeps its
volume, PDF page and the original lines. A field is filled only from those lines, and each entry
says how it was read:

* ``parse_confidence`` is high when a row gave a number, a title and a reporter in the columns
  the print uses, and the columns were told apart by the gaps in the row. It is medium when the row
  had no gap to split on, or when an artist was carried down from the row above because the row
  leaves that column blank. It is low when a field a row should have is missing.
* ``artist_basis`` says where the artist came from: ``stated`` on the row; ``ditto`` from a ditto
  mark or "Idem" on the row; ``blank`` from the row above, on a row with nothing in that column.
  ``artist_verbatim`` is only ever what the row itself says, so a carried artist is never shown as
  stated. A school ("Ec. française XVIIIe") is not an artist and goes in ``school_verbatim``.
* On some pages the machine reading runs down each column in turn. Those rows keep their number
  and file number, and their shared lines as raw text. Nothing pairs a name with a title there, so
  the artist, title, size and reporter stay blank and ``parse_confidence`` is low.

Volumes that repeat another (the ministry's annotated copies) are read too and marked
``repeat_of``. The handwriting in them is not read. Only the volumes that are not repeats are
matched. The painters' index holds no entries.

Standard library only: no database, no network and no model.
"""
from __future__ import annotations

import collections
import re
from dataclasses import dataclass
from typing import Any, Iterable, Iterator, Mapping, Optional

PATTERN = "rbs-entry-1"
LICENCE = "Licence Ouverte Etalab 2.0, as the ministry's page states"
SOURCE_PAGE = ("https://www.culture.gouv.fr/thematiques/musees/pour-les-professionnels/"
               "recherche-de-provenance-outils-et-methode/repertoire-des-biens-spolies-rbs")
SOURCE_FILES = "https://pop-perf-assets.s3.gra.io.cloud.ovh.net/mnr/RBS/"
CLAIM_LABEL = "A claim by whoever reported the loss. It says nothing about who owned the work."
TEXT_FOLDER = "records/rbs/text"
RAW_LIMIT = 1500


@dataclass(frozen=True)
class Volume:
    name: str
    title: str
    default_category: Optional[str]
    repeat_of: Optional[str] = None
    entries: bool = True
    #: A volume of one kind of goods: a page heading never changes what it holds.
    one_kind: bool = False
    #: PDF pages whose kind of goods is known from the table of contents, as (first, last, kind).
    #: A heading on those pages is a machine reading, and can be wrong; it is not read there.
    known_pages: tuple[tuple[int, int, str], ...] = ()


_TOME_II = ((1, 520, "painting_or_drawing"), (521, 554, "tapestry"), (555, 672, "sculpture"), (673, 715, "painting_or_drawing"))
VOLUMES = (
    Volume("T_2", "Tome II: tableaux, tapisseries et sculptures", "painting_or_drawing", known_pages=_TOME_II),
    Volume("T3_Meubles", "Tome III: meubles", "furniture", one_kind=True),
    Volume("T_4_T_2-3-4_S1", "Tome IV: objets d'art, and first supplement to tomes II to IV", "object",
           known_pages=((1, 406, "object"), (407, 447, "painting_or_drawing"))),
    Volume("T7_Archives_manuscrits_livres_rares", "Tome VII: archives, manuscrits et livres rares", "book", one_kind=True),
    Volume("T8_Bijoux", "Tome VIII: bijoux", "jewel", one_kind=True),
    Volume("2_supp_2_3_4_Objets_art", "Second supplement to tomes II to IV", "object"),
    Volume("3_supp_T2_3_4_7_Objets_art_livres_rares", "Third supplement to tomes II to IV and VII", "object"),
    Volume("T_2_annot", "Tome II, the annotated copy", "painting_or_drawing", repeat_of="T_2", known_pages=_TOME_II),
    Volume("T_2-3-4-7_S3_annot", "Third supplement, the annotated copy", "object",
           repeat_of="3_supp_T2_3_4_7_Objets_art_livres_rares"),
    Volume("T_4_partiel-1er_sup_aux_tomes_2-3-4-Signets_annote", "First supplement, the annotated copy", "object",
           repeat_of="T_4_T_2-3-4_S1"),
    Volume("index_general_peintres", "General index of painters", None, entries=False),
)

#: Letters of the Cyrillic alphabet that the machine reading uses for Latin ones.
_HOMOGLYPHS = str.maketrans("АВЕКМНОРСТУХаеорсухіІЅЈ", "ABEKMHOPCTYXaeopcyxiISJ")
_PAGE = re.compile(r"\f\[page (\d+)\]\n(.*?)(?=\n\f\[page |\Z)", re.S)
_FILE_NUMBER = (r"\.{0,2}\d{2}\s?[.,:]\s?\d{1,2}\s?\d{1,2}(?=[\s.,;-]|$)"  # the O.B.I.P. number: 32.663
                r"|\d{5}(?=\s)|[RF]\.\s?\d{1,5}(?:\s+R\.\s?\d{1,5})?|[MМ]\.\s?[VCСMМ]\d?\.?\s*\d[\d.]*(?:\s+R\.\s?\d{1,5})?|C\.R\.A\.?")
#: A row: an optional mark, its number or span of numbers, an optional file number, then the rest.
_ROW = re.compile(
    r"^\s*(?P<mark>[*\"'°+`]{0,2})\s*(?P<first>\d{1,5})(?:\s*(?P<bis>bis|ter)\b|(?P<noise>[a-z])(?=\s+\d\d[.,:]))?"
    r"(?:\s*(?:-|–|—|à)\s*(?P<last>\d{1,5}))?[.,]?\s*"
    r"(?:(?P<file>" + _FILE_NUMBER + r")\s*)?(?P<rest>.*)$")
_ONLY_NUMBER = re.compile(r"^\s*[*\"'°+`]{0,2}\s*\d{1,5}(?:\s*bis)?(?:\s*(?:-|–|à)\s*\d{1,5})?\s*[.,]?\s*$")
_ONLY_FILE = re.compile(r"^\s*(?:" + _FILE_NUMBER + r")\s*$")
#: A span that goes on to the next line: "2894 à".
_OPEN_SPAN = re.compile(r"^\s*[*\"'°+`]{0,2}\s*\d{1,5}\s*(?:-|–|à)\s*$")
_GAP = re.compile(r"(?:[ ]*\t[ ]*|(?:[ ]*\.[ ]*){2,}|[ ]+\.[ ]+(?=\S))+")
#: A ditto mark, or "Idem". The machine reading can leave a stray letter or number before the mark.
_DITTO = re.compile(r"^(?:[\w.-]{0,8}\s+)?(?:[»«>\"'z]\s*'?\s*){1,3}(?:\s|$)|^[Ii]dem\b\.?|^[Ii]d\.(?:\s|$)")
_SIZE = re.compile(
    r"(?:\b(?:env|environ)\.?\s*)?(?<![\d.,])(\d{1,3}(?:[.,]\s?\d{1,2})?)\s*(?:cm)?\s*[xX×хХ]\s*(\d{1,3}(?:[.,]\s?\d{1,2})?)(?![\d])\s*(?:cm\b)?")
_SCHOOL = re.compile(r"^(?:[EÉ][ce]\.|[EÉ]cole\b|[EÉ]c\b)", re.I)
_QUALIFIER = re.compile(r"\((?:attribu[ée]|[EÉ]cole|d'après|copie|genre|manière|style|suite|atelier|entourage|cercle)[^)]*\)?", re.I)
#: The printed page at the foot of a page.
_FOOT = re.compile(r"^\s*[-—–~]*\s*(\d{1,3})\s*[-—–~]+\s*$|^\s*[-—–~]+\s*(\d{1,3})\s*$")
#: A word that opens a title, so a name before it is the artist.
_TITLE_WORDS = frozenset("""portrait portraits paysage paysages scène scènes vue vues nature tête têtes étude études buste
femme homme jeune vieille vieillard enfant enfants deux trois quatre cinq six sept huit neuf dix douze un une le la les l' au
aux des du dans sur sous en vierge christ saint sainte st ste jésus sainte-famille marine marines fleurs fruits bouquet vase
bateaux village maison rue route pont moulin rivière lac mer port bord bords intérieur danseuse danseuses baigneuse baigneuses
nu nus fête concert mariage repos retour départ chasse cavalier cavaliers mère dame jeunes chevaux cheval vache vaches moutons
tableau dessin aquarelle pastel gouache esquisse sanguine peinture cadre dame groupe personnages sujet effet coin bois forêt
sous-bois cour église chapelle château jardin jardins parc allée ruines ruine temple arbre arbres ciel neige hiver été automne
printemps soleil lune nuit soir matin bataille combat petit petite petits petites grand grande grands grandes vieux vieil belle beau""".split())
_REPORTER = re.compile(
    r"(?:^|\s)(?=(?:M{1,2}\.?|[MМ]me|M[il]ne|Mile|Mlle|Mines?|Mne|Baron(?:ne)?|Comte(?:sse)?|Vicomte(?:sse)?|Marquis(?:e)?|"
    r"Duc(?:hesse)?|Prince(?:sse)?|Général|Colonel|Lt-Colonel|Commandant|Capitaine|Dr|Docteur|Prof\.?|Collection|Succession|"
    r"Société|Galerie|Maison|Musée|Bibliothèque|Idem|Idern|Id\.|C\.R\.A\.?|[СC]\.R\.A\.?|Abbé|Me|Maître|Héritiers?|Ets|Etablissements|Banque|Ville)"
    r"(?:\s|$))")
_WORD = re.compile(r"[^\W\d_]+(?:[-'][^\W\d_]+)*", re.U)
_CATEGORY = (("TAPISSERIE", "tapestry"), ("TABLEAU", "painting_or_drawing"), ("DESSIN", "painting_or_drawing"),
             ("SCULPTURE", "sculpture"), ("BOISSCULPT", "sculpture"), ("MARBRES", "sculpture"), ("BRONZES", "sculpture"),
             ("TERRESCUITES", "sculpture"), ("IVOIRES", "sculpture"), ("PIERRESSCULPT", "sculpture"),
             ("LIVRESRARES", "book"), ("LIVRES", "book"), ("MANUSCRIT", "book"), ("ARCHIVES", "book"), ("BIJOUX", "jewel"),
             ("MEUBLES", "furniture"), ("SIEGES", "furniture"), ("TAPIS", "object"), ("PIANOS", "object"),
             ("ARGENTERIE", "object"), ("PORCELAINE", "object"), ("CERAMIQUE", "object"), ("FAIENCE", "object"),
             ("PENDULES", "object"), ("ARMES", "object"), ("EMAUX", "object"), ("VERRERIE", "object"), ("ETAINS", "object"),
             ("LUSTRES", "object"), ("MINIATURES", "object"), ("TISSUS", "object"), ("DENTELLES", "object"))
#: Pages of back matter and front matter, which hold no rows.
_NOT_ROWS = ("INDEXALPHABETIQUE", "TABLEDESMATIERES", "ALPHABETISCHE", "ALPHABETICALINDEX")
#: Sections with the artist in the column before the description.
ART_CATEGORIES = frozenset({"painting_or_drawing", "sculpture", "tapestry"})
#: The widest forward jump between two rows on one page.
_LONGEST_JUMP = 80
#: A row with more lines than this has swallowed a block of a page read column by column.
LONGEST_ROW = 10
_PARTICLES = frozenset("de du des la le van der den von di da del della ten ter".split())
#: A row that starts in the middle of a line: ".847 42.711 Ecuelle". Only the next number counts.
_ROW_IN_LINE = re.compile(r"(?<=\s)[.*]?(\d{1,5})\s+\d{2}\.\d{3}\s")


@dataclass
class Row:
    """A row as it is read, before its columns are split."""

    mark: str
    first: int
    last: Optional[int]
    suffix: Optional[str]
    file_number: Optional[str]
    lines: list[str]
    column_dump: bool = False


def pages(text: str) -> Iterator[tuple[int, str]]:
    """(PDF page, its text) for each page mark the extraction wrote."""
    for match in _PAGE.finditer(text):
        yield int(match.group(1)), match.group(2)


def _plain(text: str) -> str:
    return text.translate(_HOMOGLYPHS)


def section_of(lines: Iterable[str]) -> Optional[str]:
    """The kind of goods a page heading names, or None when no heading is read."""
    for line in list(lines)[:3]:
        squeezed = re.sub(r"[^A-ZÉÈ]", "", _plain(line).upper().replace("É", "E").replace("È", "E"))
        for word, category in _CATEGORY:
            if word in squeezed:
                return category
    return None


def _rows(lines: list[str], last_number: int) -> tuple[list[Row], list[str], int]:
    """The rows of a page, the lines no row took, and the last number seen. A number is taken as a
    row only when it follows the numbers before it, because a size or a date can start a line."""
    rows: list[Row] = []
    loose: list[str] = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if _OPEN_SPAN.match(line) and i + 1 < n and _ROW.match(lines[i + 1]):
            line = line.rstrip() + " " + lines[i + 1].strip()
            i += 1
        inside = _ROW_IN_LINE.search(line)
        if inside is not None and rows and int(inside.group(1)) == (rows[-1].last or rows[-1].first) + 2 - bool(_ROW.match(line) is None):
            lines[i:i + 1] = [line[:inside.start()], line[inside.start():]]
            n += 1
            line = lines[i]
        if _ONLY_NUMBER.match(line) and i + 1 < n and (_ONLY_NUMBER.match(lines[i + 1]) or _ONLY_FILE.match(lines[i + 1])):
            used, found = _column_dump(lines, i, last_number)
            if found:
                rows.extend(found)
                last_number = found[-1].last or found[-1].first
                i = used
                continue
        match = _ROW.match(line)
        if match is not None and _is_next(match, last_number):
            first = int(match["first"])
            last = _span_end(first, match["last"])
            rows.append(Row(match["mark"], first, last, match["bis"] or match["noise"], _file_number(match["file"]), [line]))
            last_number = last or first
        elif rows and not _FOOT.match(line) and not _is_heading(line):
            rows[-1].lines.append(line)
        else:
            loose.append(line)
        i += 1
    return rows, loose, last_number


def _is_heading(line: str) -> bool:
    """A line in capitals, such as "ECOLES", is a heading between rows, not part of a description."""
    letters = [c for c in line if c.isalpha()]
    return len(letters) >= 4 and all(c.isupper() for c in letters)


def printed_page(lines: Iterable[str]) -> Optional[str]:
    """The page number printed at the foot of a page, or None when none is read."""
    found = None
    for line in lines:
        match = _FOOT.match(line)
        if match is not None:
            found = match.group(1) or match.group(2)
    return found


def _span_end(first: int, written: Optional[str]) -> Optional[int]:
    """The end of a span, written in full or by its last digits: 387-90 is 387 to 390."""
    if not written:
        return None
    if len(written) < len(str(first)):
        written = str(first)[:len(str(first)) - len(written)] + written
    return int(written)


def _file_number(found: Optional[str]) -> Optional[str]:
    return " ".join(found.split()).lstrip(".") if found else None


def _is_next(match: re.Match, last_number: int) -> bool:
    """A file number after a number makes a row, wherever it falls: the machine reading misreads
    numbers, and the numbering starts again in an annex. With no file number, the number must
    follow the numbers before it, because a size or a date can start a line."""
    if match["file"]:
        return True
    first = int(match["first"])
    rest = (match["rest"] or "").strip()
    if not rest or not last_number < first <= last_number + _LONGEST_JUMP:
        return False
    return re.match(r"^(?:[xX×хХ]\s*\d|cm\b|m\b|kg\b|%|bis\b|[.,]\s*\d)", rest) is None


def _column_dump(lines: list[str], start: int, last_number: int) -> tuple[int, list[Row]]:
    """Rows from a run of bare numbers and a run of bare file numbers, on a page read column by
    column. The lines after them hold the other columns, and are kept, unpaired, on every row."""
    numbers: list[re.Match] = []
    i = start
    while i < len(lines) and _ONLY_NUMBER.match(lines[i]):
        match = _ROW.match(lines[i])
        if match is not None:
            numbers.append(match)
        i += 1
    files: list[str] = []
    while i < len(lines) and _ONLY_FILE.match(lines[i]):
        files.append(lines[i].strip())
        i += 1
    if len(numbers) < 2 or len(files) < 2:  # an index or a table of pages has numbers, not file numbers
        return start, []
    tail: list[str] = []
    while i < len(lines) and not (_ROW.match(lines[i]) and _ROW.match(lines[i])["file"]):  # type: ignore[index]
        tail.append(lines[i])
        i += 1
    block = [line for line in lines[start:i] if line.strip()]
    rows = []
    for k, match in enumerate(numbers):
        first = int(match["first"])
        file_number = _file_number(files[k]) if len(files) == len(numbers) else None
        rows.append(Row(match["mark"], first, _span_end(first, match["last"]), match["bis"], file_number, block, column_dump=True))
    return i, rows


def _size(text: str) -> tuple[Optional[str], Optional[str], Optional[str], Optional[re.Match]]:
    """(first side, second side, the size as written, the match) of the last size in a text."""
    found = None
    for match in _SIZE.finditer(text):
        found = match
    if found is None:
        return None, None, None, None
    first = found.group(1).replace(" ", "").replace(",", ".")
    second = found.group(2).replace(" ", "").replace(",", ".")
    return first, second, found.group(0).strip(), found


def _cut_reporter(text: str) -> tuple[str, Optional[str]]:
    """(what comes before, the reporter) of a row. The print sets the reporter last, after dot
    leaders, which the machine reading turns into a gap. So what follows the last gap is the
    reporter, and a row that ends on a gap has none to read. With no gap at all, a word that opens
    a reporter ("M.", "Mme", "Collection") marks where it starts on the last line."""
    gaps = list(_GAP.finditer(text))
    if gaps:
        tail = text[gaps[-1].end():].strip()
        if tail:
            return text[:gaps[-1].start()], tail
        text = text[:gaps[-1].start()]
        if len(gaps) > 1 and _REPORTER.match(" " + text[gaps[-2].end():].strip()):  # a reporter, then a trailing gap
            return text[:gaps[-2].start()], text[gaps[-2].end():].strip()
    last_line = text.rfind("\n") + 1
    hits = list(_REPORTER.finditer(text, last_line))
    if hits and not gaps:
        return text[:hits[-1].start()], text[hits[-1].start():].strip()
    return text, None


def _opens_a_title(word: str) -> bool:
    word = word.strip(".,:;«»\"'").lower()
    return word in _TITLE_WORDS or word.startswith(("l'", "l’"))


def _looks_like_a_name(text: str) -> bool:
    """Up to five words with a capital at the start and no sentence in them, or a school."""
    if _SCHOOL.match(text):
        return True
    words = _WORD.findall(text)
    if not 1 <= len(words) <= 5 or not words[0][:1].isupper() or sum(map(len, words)) < 3:
        return False
    if any(w[:1].islower() and w.casefold() not in _PARTICLES and not w.startswith(("d'", "d’")) for w in words):
        return False
    return re.search(r"[^\W\d_]{4}\.\s|[:;]", text) is None


def split_artist(body: str, known: set[str]) -> tuple[Optional[str], str, str]:
    """(the artist column, the title column, how they were told apart: gap, known, title_word or none)."""
    head = body.strip()
    if head.split()[:1] and _opens_a_title(head.split()[0]):
        return None, head, "none"
    parts = _GAP.split(head, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip() and len(parts[0]) <= 60 and _looks_like_a_name(parts[0]):
        return parts[0].strip(" .\t"), parts[1].strip(), "gap"
    words = head.split()
    for size in range(min(6, len(words)), 0, -1):
        name = " ".join(words[:size])
        if name.strip(" .") in known:
            return name.strip(" ."), " ".join(words[size:]), "known"
    for i, word in enumerate(words[1:7], start=1):
        if _opens_a_title(word) and _looks_like_a_name(" ".join(words[:i])):
            return " ".join(words[:i]).strip(" ."), " ".join(words[i:]), "title_word"
    spaced = re.split(r"[ \t]{2,}", head, maxsplit=1)
    if len(spaced) == 2 and spaced[1][:1].isupper() and _looks_like_a_name(spaced[0]):
        return spaced[0].strip(" ."), spaced[1], "spaces"
    if words and words[0] in {name.split()[0] for name in known if " " in name}:  # a forename seen in this volume
        i = 1
        while i < len(words) and words[i].casefold() in _PARTICLES:
            i += 1
        if i < len(words) and words[i][:1].isupper():
            return " ".join(words[:i + 1]).strip(" ."), " ".join(words[i + 1:]), "forename"
    return None, head, "none"


def _clean_title(text: str) -> str:
    text = _GAP.sub(" ", text)
    return " ".join(text.split()).strip(" .-—")


def read_row(row: Row, volume: Volume, page: int, category: str, known: set[str],
             above: Optional[str]) -> dict[str, Any]:
    """One entry, with only what its lines say."""
    number = str(row.first) + (f" {row.suffix}" if row.suffix else "") + (f"-{row.last}" if row.last else "")
    entry: dict[str, Any] = {
        "ref": f"rbs:{volume.name}:p{page}:{number.replace(' ', '')}", "volume": volume.name, "volume_title": volume.title,
        "pdf_page": page, "number": number, "file_number": row.file_number, "photo_mark": "*" in row.mark or None,
        "category": category, "raw_text": "\n".join(row.lines)[:RAW_LIMIT], "raw_cut": len("\n".join(row.lines)) > RAW_LIMIT,
        "pattern": PATTERN, "repeat_of": volume.repeat_of}
    if row.column_dump or len(row.lines) > LONGEST_ROW:
        return entry | {"parse_confidence": "low", "parse_note": "column_dump", "artist_basis": None}
    first = _ROW.match(row.lines[0])
    assert first is not None
    joined = "\n".join([first["rest"], *row.lines[1:]])
    last_size = _size(joined)
    body = joined
    reporter: Optional[str] = None
    if last_size[3] is not None and last_size[3].end() >= len(joined.rstrip()) - 70:
        body, tail = joined[:last_size[3].start()], joined[last_size[3].end():]
        reporter = " ".join(_GAP.sub(" ", tail).split()).strip(" .") or None
    else:
        body, reporter = _cut_reporter(joined.rstrip(" \n"))
        reporter = " ".join(reporter.split()) if reporter else None
    if reporter is not None and not re.search(r"[^\W\d_]{2}", reporter):
        reporter = None
    if volume.name == "T8_Bijoux":  # a claimant's heading, then the goods
        return entry | {"parse_confidence": "low", "parse_note": "claimant_heading", "artist_basis": None,
                        "reporter_verbatim": " ".join(joined.split("\n")[0].split()) or None}
    size_fields = {"size_first_cm": last_size[0], "size_second_cm": last_size[1], "size_verbatim": last_size[2]}
    reporter_ditto = bool(reporter and re.match(r"^(?:[Ii]de[mr]n?|[Ii]d\.)\W*$", reporter))
    gap_seen = bool(_GAP.search(joined))
    body = body.strip()
    note: list[str] = []
    fields: dict[str, Any] = {}
    if category in ART_CATEGORIES:
        ditto = _DITTO.match(body)
        school = None
        basis: Optional[str]
        if ditto is not None:
            artist, title, how = None, body[ditto.end():].strip(" .\t"), "ditto"
            basis = "ditto"
        else:
            artist, title, how = split_artist(body, known)
            artist = " ".join(artist.split()).rstrip(" «»\"") if artist else None
            basis = "stated" if artist else "blank"
        if artist and _SCHOOL.match(artist):
            school, artist = artist, None
            basis = "school"
        qualifier = None
        if artist:
            found = _QUALIFIER.search(artist)
            if found is None and re.match(r"^\s*\(", title):
                carried = _QUALIFIER.match(title.strip())
                if carried is not None:
                    artist, title, found = f"{artist} {carried.group(0)}", title.strip()[carried.end():].strip(" .\t"), carried
            if found is not None:
                qualifier = found.group(0).strip("() ")
        fields |= {"artist_verbatim": artist, "artist_basis": basis, "artist_carried": above if basis in ("ditto", "blank") else None,
                   "artist_qualifier": qualifier, "school_verbatim": school}
        if how in ("none", "title_word", "forename"):
            note.append(f"artist_split_{how}")
        if basis == "blank":
            note.append("artist_blank")
    else:
        title = body
        fields |= {"artist_basis": None}
    title = _clean_title(title)
    fields |= {"title_verbatim": title or None, "reporter_verbatim": reporter, "reporter_ditto": reporter_ditto or None}
    if not title or not reporter:
        confidence = "low"
        note.append("no_title" if not title else "no_reporter")
    elif note or not gap_seen:
        confidence = "medium"
        if not gap_seen:
            note.append("no_gap")
    else:
        confidence = "high"
    return entry | size_fields | fields | {"parse_confidence": confidence, "parse_note": ",".join(note) or None}


def read_volume(volume: Volume, text: str, counts: collections.Counter) -> Iterator[dict[str, Any]]:
    """The entries of one volume, in page order. Every line is counted as used or not used."""
    all_pages = list(pages(text))
    counts[f"rbs_pages_{volume.name}"] = len(all_pages)
    if not volume.entries:
        counts["rbs_volumes_with_no_entries"] += 1
        return
    category = volume.default_category or "object"
    last_number = 0
    pending: list[tuple[int, str, Row]] = []
    printed: dict[int, Optional[str]] = {}
    for page, body in all_pages:
        lines = body.split("\n")
        squeezed = re.sub(r"[^A-Z]", "", _plain(" ".join(lines[:3])).upper())
        if any(word in squeezed for word in _NOT_ROWS):
            counts["rbs_pages_front_or_back_matter"] += 1
            continue
        known = next((kind for first, last, kind in volume.known_pages if first <= page <= last), None)
        found = known or (None if volume.one_kind else section_of(lines))
        if found is not None and found != category:
            category, last_number = found, 0
        printed[page] = printed_page(lines)
        rows, loose, last_number = _rows(lines, last_number)
        pending.extend((page, category, row) for row in rows)
        counts[f"rbs_pages_with_rows_{volume.name}"] += 1 if rows else 0
        counts["rbs_lines_not_in_a_row"] += sum(1 for line in loose if line.strip())
    artists = _known_artists(row for _, _, row in pending)
    above: Optional[str] = None
    seen: set[str] = set()
    for page, section, row in pending:
        entry = read_row(row, volume, page, section, artists, above) | {"printed_page": printed.get(page)}
        if entry["ref"] in seen:
            counts["rbs_rows_same_number_same_page"] += 1
            entry["ref"] += f"#{counts['rbs_rows_same_number_same_page']}"
        seen.add(entry["ref"])
        if entry.get("artist_verbatim"):
            above = entry["artist_verbatim"]
        elif entry.get("school_verbatim") or entry.get("parse_note") == "column_dump":
            above = None
        counts[f"rbs_entries_{volume.name}"] += 1
        counts[f"rbs_confidence_{entry['parse_confidence']}{'_repeat' if volume.repeat_of else ''}"] += 1
        yield entry


def _known_artists(rows: Iterable[Row]) -> set[str]:
    """Artist columns that a gap sets off, used to split a row with no gap. Read in the same volume."""
    known: collections.Counter = collections.Counter()
    for row in rows:
        if row.column_dump:
            continue
        match = _ROW.match(row.lines[0])
        if match is None:
            continue
        parts = _GAP.split(match["rest"].strip(), maxsplit=1)
        if len(parts) != 2 or not 2 < len(parts[0]) <= 45 or not (_GAP.search(parts[1]) or _SIZE.search(parts[1])):
            continue  # with no second gap, the one gap may be the one before the reporter
        if _looks_like_a_name(parts[0]) and not any(_opens_a_title(w) for w in parts[0].split()):
            known[parts[0].strip(" .")] += 1
    return {name for name, seen in known.items() if len(name.split()) >= 2 or seen >= 2}


def read_all(texts: Mapping[str, str], counts: collections.Counter) -> Iterator[dict[str, Any]]:
    """Every volume's entries. ``texts`` is volume name -> the saved text."""
    for volume in VOLUMES:
        yield from read_volume(volume, texts[volume.name], counts)
