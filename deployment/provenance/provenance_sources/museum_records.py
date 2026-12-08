"""Read the SMK, Rijksmuseum and Joconde records into the attributes the museum source publishes.

Each reader gives ``(attrs, events)``: ``attrs`` has the keys of a parsed museum record and each
event has the keys of a parsed ownership step, so ``records.py`` publishes them through the same
code as the other museums. Nothing here imports OKG, so it can run read-only on the host.

A blank field stays blank. A value that is present and cannot be read also stays blank, its text
stays in the matching ``*_verbatim`` attribute, and it is counted under a reason. Every count
starts with the source's name.

Ownership steps are read for dates. A year in brackets or quotation marks is left out: it is
a life date or a quoted inventory. Hedging words in Danish, French and Dutch set ``uncertain``,
because the war-gap check only knows English ones.

That check also reads holders in English, so a step in another language says in ``event_type``
what the reader made of it, and no other check reads that field: ``holding`` is a holder or a work
kept, in words the check cannot see, and ``unread`` means the words were not understood. An SMK or
Dutch step keeps no ``event_type`` only when it is read as a sale that names no buyer: only that
ends a holding, so only that can stand beside a finding.
"""
from __future__ import annotations

import collections
import csv
import html
import io
import json
import re
from typing import Any, Iterable, Iterator, Mapping, Optional

Reading = tuple[dict[str, Any], list[dict[str, Any]]]

#: Joconde's own word for painting in its Domaine field, which holds a list of domains.
JOCONDE_DOMAIN = "peinture"
#: Joconde gives a size with no unit in about half its rows. A side under 4 may be in metres. A side
#: outside the wider limits is most often a slip, whatever unit it states ("H. en m 54"), so it is
#: blanked and counted. That also blanks a few real murals over 10 m.
SMALLEST_UNSTATED_CM = 4.0
SMALLEST_STATED_CM = 1.0
LARGEST_CM = 1000.0
CM_STATED = "cm stated"
CONVERTED = "converted to cm from a stated unit"
UNSTATED = "no unit stated, read as cm"
HOLDING, UNREAD = "holding", "unread"

_YEAR = r"(1[0-9]{3}|20[0-2][0-9])"
#: A year; not a lot, catalogue or inventory number, nor a price.
_YEARS = re.compile(r"(?i)(?<![\d$£€.,#/-])(?<!lot )(?<!no\. )(?<!nos\. )(?<!no )(?<!nr\. )(?<!inv\. )(?<!cat\. )"
                    r"(?<!fl\. )(?<!frs\. )(?<!kr\. )(1[4-9][0-9]{2}|20[0-2][0-9])"
                    r"(?![\d])(?!,\d{3})(?!-\d)(?!\s*(?:£|kr\b|gns\b|rdl\b|fl\b))")
_ANY_YEAR = re.compile(r"(?<!\d)" + _YEAR + r"(?!\d)")
#: Something inside brackets or quotation marks is not a date of the step.
_ASIDE = re.compile(r"\([^()]*\)|\[[^\[\]]*\]|‘[^‘’]*’|“[^“”]*”|\"[^\"]*\"")
_LOOSE = (("by", r"\bby\s+(?:\d{1,2}\s+)?(?:[A-Z][a-z]+\s+)?\d{4}|\bsenest\b|\bfør\s+\d"),
          ("before", r"\bbefore\s+(?:\d{1,2}\s+)?(?:[A-Z][a-z]+\s+)?\d{4}|\bavant\s+\d|\binden\s+\d|\bv[oó]{2}r\s+\d"),
          ("after", r"\bafter\s+(?:\d{1,2}\s+)?(?:[A-Z][a-z]+\s+)?\d{4}|\baprès\s+\d|\befter\s+\d|\bna\s+\d"),
          ("circa", r"\bc\.\s*\d|\bca\.?\s*\d|\bcirca\b|\babout\s+\d|\bvers\s+\d|\bomkring\b|\bomstreeks\b|\bongeveer\b|\d{4}\s+(?:ca\.|vers\b)"),
          ("decade", r"\b\d{4}['\u2019]?(?:e?rne|s)\b"))
_LOOSE_RE = tuple((name, re.compile(pattern, re.IGNORECASE)) for name, pattern in _LOOSE)
#: Words that hedge a step, in English, Danish, French and Dutch. "Between two years" says when, not how long.
_HEDGE = re.compile(r"\?|\b(?:between|entre|mellem|tussen)\s+\d|\b(?:probably|possibly|perhaps|presumably|muligvis|antagelig\w*|formodentlig|eventuelt"
                    r"|vistnok|måske|sandsynligvis|tilsyneladende|peut-être|probablement|sans doute"
                    r"|vraisemblablement|présumé\w*|supposé\w*|mogelijk\w*|waarschijnlijk|vermoedelijk|wellicht|misschien)\b", re.IGNORECASE)


def _text(value: Any) -> Optional[str]:
    text = "" if value is None else str(value).strip()
    return text or None


#: A hyphenated span of years, "1942-44" or "1941-1970". It may not be part of a longer number or code.
_YEAR_RANGE = re.compile(r"(?<![\w-])(1[4-9][0-9]{2}|20[0-2][0-9])\s*-\s*(\d{4}|\d{2})(?![\w-])")


def _two_years(hit: re.Match[str]) -> str:
    first, second = hit.group(1), hit.group(2)
    second = second if len(second) == 4 else first[:2] + second
    return f"{first} {second}" if int(second) > int(first) else hit.group(0)


def outside_asides(text: str) -> str:
    """The text without brackets and quotations, one inside another too."""
    while True:
        cut = _ASIDE.sub(" ", text)
        if cut == text:
            return text
        text = cut


def read_step(sequence: int, text: str, paren_years: bool = False) -> dict[str, Any]:
    """One ownership step. With ``paren_years``, a lone year in brackets is the step's date."""
    body = text.replace(" ", " ")
    if paren_years:  # "Redon Odilon (1916)"
        body = re.sub(r"\(\s*((?:vers|avant|après|en)?\s*\d{4}\s*\??)\s*\)", r" \1 ", body)
    body = _YEAR_RANGE.sub(_two_years, outside_asides(body))
    years = [int(y) for y in _YEARS.findall(body)]
    qualifier = next((name for name, pattern in _LOOSE_RE if pattern.search(body)), None)
    return {"sequence": sequence, "text": text, "start_year": min(years) if years else None,
            "end_year": max(years) if years else None, "date_qualifier": qualifier,
            "uncertain": bool(_HEDGE.search(body))}


def _one_side(values: Iterable[float]) -> Optional[str]:
    """The side when the values agree, else None."""
    found = {round(v, 2) for v in values}
    return f"{found.pop():g}" if len(found) == 1 else None


def _sides(heights: list[float], widths: list[float], unit_stated: bool, name: str,
           counts: collections.Counter) -> tuple[Optional[str], Optional[str]]:
    """The size, counted. Several different values for one side stay blank."""
    height, width = _one_side(heights), _one_side(widths)
    if (heights and height is None) or (widths and width is None):
        counts[f"{name}_size_several"] += 1
        return None, None
    if height is None or width is None:
        counts[f"{name}_size_one_side"] += 1
    counts[f"{name}_size_read" if unit_stated else f"{name}_size_read_no_unit"] += 1
    return height, width


# SMK ---------------------------------------------------------------------------------------

#: Where a note's list of the rooms and buildings the work hung in begins. It is spelled many ways.
_SMK_LOCATIONS = re.compile(r"(?i)\bpl\w*ng\w*hist\w*\s*:?|\bplacering\s*:")
_SMK_HOLDER = re.compile(r"(?i)\barv|\bnedarv|efterkomm|\beje|ejer|samling|familie|\btilh|\bhos\b|\bkøbt\b|(?<!ej )\bsolgte?\b[^.]*\btil\b"
                         r"|\berhvervet\b|\bskænket\b|\bgave\b|\boverdraget\b|\boverg|\bbestilt\b")
_SMK_NOT_A_HOLDING = re.compile(r"(?i)\budstill|\bdeponeret|\bkatalog|\bfortegnelse|\bmit bedste|\blitteratur")
#: The work stayed: "Dansk privateje siden 1836", "tog Hammerich maleriet med sig", "(ikke solgt)".
_SMK_KEPT = re.compile(r"(?i)\w+eje\b|\bprivat|\bsiden\b|\bindtil\b|\bmed sig\b|\bforblev\b|\bbeholdt\b|\bstadig\b|\bendnu\b"
                       r"|\b(?:ej|ikke)\s+solgt\b|\busolgt\b")
#: A sale that names who bought: "solgt den 17. juni 2008 til ...", "erhvervede maleriet", or a name
#: after the catalogue number, "kat. 24. Alfred Bramsen (1918)".
_SMK_BUYER = re.compile(r"\b(?:kat|nr)\b\.?(?:\s*nr\.?)?\s*\d+\w*\s*[.,:;]\s+(?:[a-zæøå]+\s+)?[A-ZÆØÅ][\w.-]+\s+[A-ZÆØÅ.]"
                        r"|(?i:\b(?:solgte?|\w*auktion\w*)\b.*\btil\b|\berhverve\w*|\w*købt\w*|\bkøber\w*)")
_SMK_SALE = re.compile(r"(?i)auktion|\baktion\b|\bsolgte?\b|\bsalg\b")
#: A note about a sale, not a sale: "cf. Louise af Danners auktion", "Auktionsåret angives som 1920".
_SMK_NOTE = re.compile(r"(?i)\b(?:cf|jf|jfr)\.|\bangives\b")
#: A step that is a person or a place: "lensbaronesse Rigmor Gyldenkrone, 1927", "1780rne: i Palazzo Caregha".
_SMK_NAME = re.compile(r"^(?:(?:ca\.\s*)?\d{4}\w*\s*:\s*)?(?:[\w.,]+\s+){0,2}[A-ZÆØÅ][\w.'-]+(?:\s+(?:von|van|de|af|du|la))?\s+[A-ZÆØÅ][\w.'-]+")
#: The end of a sentence; three letters or digits before the stop pass over "Mr." and "C.W.".
_SMK_BREAK = re.compile(r"(?<=[a-zæøå0-9]{3})\.\s+(?=[A-ZÆØÅ])|(?<=\))\.\s+(?=[A-ZÆØÅ])|;\s+")
_SMK_NET = ("netto", "nettomål")
_SMK_SHEET = ("bladmaal", "bladmål")
_SMK_UNIT_CM = {"centimeter": 1.0, "millimeter": 0.1, None: 1.0}


def smk_ownership(notes: Iterable[Any], counts: collections.Counter) -> Optional[str]:
    """The notes without the location history, which records where the work hung, not who held it."""
    kept = []
    for note in notes:
        text = str(note)
        hit = _SMK_LOCATIONS.search(text)
        if hit:
            counts["smk_location_history_left_out"] += 1
            text = text[:hit.start()]
        if text.strip():
            kept.append(text.strip())
    return "\n".join(kept) or None


def smk_step_kind(piece: str) -> Optional[str]:
    """What a step with no party holds. None is a sale that names no buyer, which ends a holding."""
    if _SMK_KEPT.search(piece) or _SMK_BUYER.search(piece):
        return HOLDING
    if _SMK_NOTE.search(outside_asides(piece)):
        return UNREAD
    if _SMK_SALE.search(piece):
        return None
    return HOLDING if _SMK_NAME.match(piece) else UNREAD


def smk_steps(text: Optional[str], counts: collections.Counter) -> list[dict[str, Any]]:
    """One step per line or sentence, since many notes run several holders into one paragraph.

    The war-gap check looks for a named holder in English, so a step whose Danish words say someone
    held or bought the work carries them as its party: without that, a work that stayed in one
    family reads as an unexplained break. It is the step's text, not a name. Any other step says
    what it holds in ``event_type``. A step that records an exhibition, a deposit or a book says
    nothing of who held the work, so its year is not a date of ownership: it stays in the text,
    undated."""
    lines = [re.sub(r"^[\s\-–]+", "", line).strip() for line in re.split(r"[\r\n]+", text or "")]
    pieces = [p.strip() for line in lines for p in _SMK_BREAK.split(line)]
    out = []
    for i, piece in enumerate((x for x in pieces if x), 1):
        step = read_step(i, piece)
        holder = _SMK_HOLDER.search(piece)
        if _SMK_NOT_A_HOLDING.search(piece) and step["start_year"] is not None and not holder:
            counts["smk_steps_dates_not_of_ownership"] += 1
            step |= {"start_year": None, "end_year": None, "date_qualifier": None}
        if holder:
            step |= {"party_name": piece[:200], "party_role": "owner"}
        else:
            step["event_type"] = smk_step_kind(piece)
        if step["start_year"] != step["end_year"]:  # two years in prose need not be one holder's span
            step["uncertain"] = True
        out.append(step)
    return out


def smk_size(dimensions: list[Mapping[str, Any]], counts: collections.Counter) -> dict[str, Optional[str]]:
    """The size without the frame: Netto, else a size that names no part, else the sheet. Brutto is
    the framed size. A size in another unit stays blank."""
    out = {"height_cm": None, "width_cm": None, "size_basis": None}
    if not dimensions:
        counts["smk_size_blank"] += 1
        return out
    def part_of(row: Mapping[str, Any]) -> str:
        return str(row.get("part") or "").lower()
    sides = [row for row in dimensions if row.get("type") in ("højde", "bredde")]
    for parts in (_SMK_NET, ("",), _SMK_SHEET):
        chosen = [row for row in sides if part_of(row) in parts]
        if chosen:
            break
    else:
        counts["smk_size_only_framed" if sides else "smk_size_no_height_or_width"] += 1
        return out
    if any(row.get("unit") not in _SMK_UNIT_CM for row in chosen):
        counts["smk_size_other_unit"] += 1
        return out
    values = {side: [float(row["value"]) * _SMK_UNIT_CM[row.get("unit")] for row in chosen if row["type"] == side]
              for side in ("højde", "bredde")}
    stated = all(row.get("unit") for row in chosen)
    out["height_cm"], out["width_cm"] = _sides(values["højde"], values["bredde"], stated, "smk", counts)
    if out["height_cm"] or out["width_cm"]:
        millimetres = any(row.get("unit") == "millimeter" for row in chosen)
        out["size_basis"] = UNSTATED if not stated else CONVERTED if millimetres else CM_STATED
    return out


def smk_acquired(row: Mapping[str, Any], counts: collections.Counter) -> tuple[Optional[int], Optional[str]]:
    """(year, the text it comes from). The date field is the earliest date; the precision field
    holds the latest one, or a phrase. Two different years are a span, which gives no year. A
    deposit is not an acquisition."""
    date, precision = _text(row.get("acquisition_date")), _text(row.get("acquisition_date_precision"))
    if date is None:
        counts["smk_acquisition_blank"] += 1
        return None, precision
    verbatim = f"{date[:10]}; {precision}" if precision else date[:10]
    if str(row["object_number"]).upper().startswith("DEP"):
        counts["smk_acquisition_deposit"] += 1
        return None, verbatim
    if precision and re.match(r"\d{4}", precision) and precision[:4] != date[:4]:
        counts["smk_acquisition_span"] += 1
        return None, verbatim
    counts["smk_acquisition_read"] += 1
    return int(date[:4]), verbatim


def read_smk(row: Mapping[str, Any], counts: collections.Counter) -> Reading:
    counts["smk_rows_read"] += 1
    number = str(row["object_number"])
    titles = row.get("titles") or []
    title = next((t.get("title") for t in titles if t.get("type") == "museumstitel"),
                 titles[0].get("title") if titles else None)
    spans = row.get("production_date") or []
    ends = [int(s["end"][:4]) for s in spans if re.match(r"\d{4}", str(s.get("end")))]
    acquired, verbatim = smk_acquired(row, counts)
    ownership = smk_ownership(row.get("object_history_note") or [], counts)
    return ({"object_id": number, "institution": "Statens Museum for Kunst", "accession_number": number,
             "title": title, "artist_names": list(row.get("artist") or []),
             **smk_size(row.get("dimensions") or [], counts),
             "dimensions": json.dumps(row["dimensions"], ensure_ascii=False) if row.get("dimensions") else None,
             "end_year": max(ends) if ends else None,
             "made_verbatim": "; ".join(str(s["period"]) for s in spans if s.get("period"))
             or "; ".join(row.get("production_dates_notes") or []) or None,
             "acquisition_year": acquired, "acquisition_verbatim": verbatim, "provenance_text": ownership,
             "rights": _text(row.get("rights"))}, smk_steps(ownership, counts))


# Rijksmuseum --------------------------------------------------------------------------------

_AAT = "http://vocab.getty.edu/aat/"
_EN, _NL = _AAT + "300388277", _AAT + "300388256"
_NOTE_PROVENANCE, _NOTE_CREDIT, _NOTE_SIZE = "300444174", "300026687", "300435430"
_NOTE_MAKER, _NOTE_MAKER_ROLE = "300435417", "300435416"
_NAME_PRIMARY = "300404670"
_RIJKS_UNITS = {_AAT + "300379098": 1.0, _AAT + "300379097": 0.1}
#: How the museum names the part it measured. A frame or outer size is not the painting's size.
_RIJKS_SUPPORT = {"drager", "support", "doek", "doekmaat", "paneel", "canvas", "panel", "schildering", "schilderij",
                  "beschilderd oppervlak", "painted surface", "originele drager", "original support"}
_RIJKS_SIGHT = {"dagmaat", "sight size"}
_RIJKS_FRAME = {"lijst", "frame", "buitenmaat", "outer size", "outersize"}
_RECEIVED = re.compile(r"\bthe museum\b(?! of)")
_LOAN = re.compile(r"\bon loan\b|\bloan\b", re.IGNORECASE)
_RETURNED = re.compile(r"\breturned\b|\brestituted\b|\bback to\b", re.IGNORECASE)
_RIJKS_HOLDER = re.compile(
    r"(?i)^[?\s]*(?:or,?\s+)?(?:collection|private collection|the dealers?|dealer|by whom"
    r"|from |his |her |their |its |purchased by|bought by|on loan|donated|bequeathed|by descent)"
    r"|\bto the dealers?\b|\bby descent\b")
#: "or Graham Kinnaird", a second possible holder; a buyer named straight after the price: "fl. 13,500, Isaäc de Bruijn".
_RIJKS_KEPT = re.compile(r"^[?\s]*or,?\s+[A-Z]|(?:\bfl\.|£|\bgns\.?)\s*[\d.,]+,\s+[A-Z]")
#: The museum labels some Dutch text as English, so the words tell: a step with none of these,
#: outside brackets and quotation marks, is not read as English. "In", "of" and "museum" are Dutch
#: too, and only lower case counts, so that a name such as Witte de With says nothing.
_RIJKS_ENGLISH = re.compile(r"\b(?:the|to|from|by|with|his|her|their|its|sale|collection|dealer|purchased|bought"
                            r"|transferred|inventory|recorded|mentioned|commissioned|estate|private|confiscated|recuperation)\b")
_RIJKS_NL_HOLDER = re.compile(r"(?i)\b(?:collectie|verzameling|aangekocht|gekocht|verworven|schenking|geschonken|legaat"
                              r"|bruikleen|overgedragen|eigendom|bezit|erven|nalatenschap|vererfd|aankoop|kunsthandel\w*|tot)\b")
_RIJKS_NL_SALE = re.compile(r"(?i)\b(?:veiling|geveild|verkocht|verkoop)\b")
#: A sale that names a buyer, or that did not sell.
_RIJKS_NL_BUYER = re.compile(r"(?i)\b(?:aan|door|naar|bij|koper\w*|\w*gekocht|ingekocht|opgehouden|niet)\b|(?:\bf|ƒ)\s*[\d.,]+,\s+[A-Z]")
#: "…", the museum's mark of a gap, and "Inv.", what is left of a heading.
_NO_WORD = re.compile(r"^(?:[\W\d_]*|Inv\.?)$")


def _classes(node: Mapping[str, Any]) -> set[str]:
    return {str(c.get("id", "")).rsplit("/", 1)[-1] for c in node.get("classified_as", [])}


def _language(node: Mapping[str, Any]) -> str:
    languages = node.get("language") or [{}]
    return str(languages[0].get("id", ""))


def _notes(node: Mapping[str, Any], kind: str) -> list[str]:
    """The statements of one kind, in English when there are any, else in Dutch, else any."""
    found = [n for n in node.get("referred_to_by", []) if kind in _classes(n) and n.get("content")]
    for language in (_EN, _NL):
        chosen = [str(n["content"]) for n in found if _language(n) == language]
        if chosen:
            return chosen
    return [str(n["content"]) for n in found]


def rijks_notation(node: Mapping[str, Any]) -> list[str]:
    notation = node.get("notation", [])
    return [str(n.get("@value")) for n in (notation if isinstance(notation, list) else [notation])
            if isinstance(n, dict) and n.get("@language") == "en"]


def rijks_plain(text: str) -> str:
    """The provenance without its markup; a paragraph ends a step."""
    text = re.sub(r"(?i)</p>\s*(?=\S)", "; ", text)
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def rijks_steps(text: Optional[str]) -> list[str]:
    """The steps between semicolons, outside brackets and quotation marks. Footnotes in braces go,
    and so do their semicolons, and so does a heading in asterisks. A step that is only an ellipsis
    stays: the museum marks a gap."""
    body = text or ""
    while "{" in body:
        cut = re.sub(r"\{[^{}]*\}", " ", body)
        if cut == body:
            break
        body = cut
    body = re.sub(r"\*\*.*?\*\*", " ", body)
    body = re.sub(r"‘(?=[st][ -])", "'", body)  # "‘s-Graveland" opens no quotation
    steps, current, depth = [], [], 0
    for char in body:
        if char in "([‘“":
            depth += 1
        elif char in ")]”" or (char == "’" and depth > 0):
            depth = max(0, depth - 1)
        if char == ";" and depth == 0:
            steps.append("".join(current))
            current = []
        else:
            current.append(char)
    steps.append("".join(current))
    return [s for s in (" ".join(step.split()) for step in steps) if s]


def rijks_dutch_kind(body: str) -> Optional[str]:
    """What a step not in English holds. None is a sale that names no buyer, which ends a holding."""
    sale = _RIJKS_NL_SALE.search(body)
    if _RIJKS_NL_HOLDER.search(body) or (sale and _RIJKS_NL_BUYER.search(body)):
        return HOLDING
    return None if sale else UNREAD


def rijks_step(sequence: int, text: str) -> dict[str, Any]:
    """A step; one naming a holder carries its text as the party, because the war-gap check does
    not read "collection X," or "by whom" as a holder and would report a false break. The check
    reads other English itself. A step not in English says what it holds in ``event_type``."""
    step = read_step(sequence, text)
    body = outside_asides(text)
    if _RIJKS_HOLDER.search(text):
        step |= {"party_name": text[:200], "party_role": "owner"}
    elif _RIJKS_KEPT.search(body):
        step["event_type"] = HOLDING
    elif not _RIJKS_ENGLISH.search(body) and not _NO_WORD.match(text.strip()):
        step["event_type"] = rijks_dutch_kind(body)
    return step


def rijks_acquired(steps: list[str], credit: list[str], counts: collections.Counter) -> Optional[int]:
    """The year of the last step saying the museum received the work, unless it is on loan. The
    record has no date field for this, so a work with no history has no year."""
    if any(line.lower().startswith("on loan") for line in credit):
        counts["rijks_acquisition_on_loan"] += 1
        return None
    for step in reversed(steps):
        hit = _RECEIVED.search(step)
        if hit is None or _LOAN.search(step) or _RETURNED.search(step):
            continue
        after = read_step(0, step[hit.end():])
        whole = read_step(0, step)
        first, last = after["start_year"], after["end_year"]
        if first is not None and first == last:
            counts["rijks_acquisition_read"] += 1
            return first
        if (first is None and whole["start_year"] is not None and whole["start_year"] == whole["end_year"]
                and whole["date_qualifier"] != "circa"):
            counts["rijks_acquisition_read"] += 1
            return whole["start_year"]
        counts["rijks_acquisition_unread"] += 1
        return None
    counts["rijks_acquisition_not_stated"] += 1
    return None


def rijks_size(record: Mapping[str, Any], counts: collections.Counter) -> dict[str, Optional[str]]:
    """The painting's own size: the support, else a size that names no part, else the sight size."""
    out = {"height_cm": None, "width_cm": None, "size_basis": None}
    groups: dict[str, list[tuple[str, float]]] = collections.defaultdict(list)
    other_unit = False
    for row in record.get("dimension", []):
        kinds = {v for c in row.get("classified_as", []) for v in rijks_notation(c)}
        side = "height" if "height" in kinds else "width" if "width" in kinds else None
        if side is None:
            continue
        names = {str(n.get("content", "")).strip().lower() for n in row.get("identified_by", [])}
        unit = _RIJKS_UNITS.get(row.get("unit", {}).get("id"))
        if unit is None:
            other_unit = True
            continue
        group = ("frame" if names & _RIJKS_FRAME else "support" if names & _RIJKS_SUPPORT
                 else "sight" if names & _RIJKS_SIGHT else "plain" if not names else "other")
        groups[group].append((side, float(row["value"]) * unit, ))
    chosen = next((groups[g] for g in ("support", "plain", "sight") if groups.get(g)), None)
    if chosen is None:
        reason = ("other_unit" if other_unit else "only_framed" if groups.get("frame")
                  else "other_part" if groups.get("other") else "blank")
        counts[f"rijks_size_{reason}"] += 1
        return out
    heights = [v for side, v in chosen if side == "height"]
    widths = [v for side, v in chosen if side == "width"]
    out["height_cm"], out["width_cm"] = _sides(heights, widths, True, "rijks", counts)
    if out["height_cm"] or out["width_cm"]:
        out["size_basis"] = CM_STATED
    return out


def rijks_makers(record: Mapping[str, Any]) -> list[str]:
    """The museum's own wording of each maker, "workshop of" and the like included."""
    production = record.get("produced_by") or {}
    names: list[str] = []
    for part in production.get("part") or []:
        names += _notes(part, _NOTE_MAKER)
    if not names:
        names = _notes(production, _NOTE_MAKER_ROLE)
    return list(dict.fromkeys(names))


def rijks_made(record: Mapping[str, Any]) -> tuple[Optional[int], Optional[str]]:
    spans = (record.get("produced_by") or {}).get("timespan") or []
    spans = spans if isinstance(spans, list) else [spans]
    ends = [int(s["end_of_the_end"][:4]) for s in spans if re.match(r"\d{4}", str(s.get("end_of_the_end")))]
    words = [str(n["content"]) for s in spans for n in s.get("identified_by", [])
             if _language(n) == _EN and n.get("content")]
    return (max(ends) if ends else None), ("; ".join(words) or None)


def rijks_title(record: Mapping[str, Any]) -> Optional[str]:
    names = [n for n in record.get("identified_by", []) if n.get("type") == "Name" and n.get("content")]
    for language in (_EN, _NL):
        for name in names:
            if _language(name) == language and _NAME_PRIMARY in _classes(name):
                return str(name["content"])
    return str(names[0]["content"]) if names else None


def read_rijks(row: Mapping[str, Any], counts: collections.Counter) -> Optional[Reading]:
    """A record, or None when no class of it names a painting."""
    counts["rijks_rows_read"] += 1
    record = row["record"]
    classes = [v for c in record.get("classified_as", []) for v in rijks_notation(c)]
    if not any("painting" in name for name in classes):
        counts["rijks_left_out_not_a_painting"] += 1
        return None
    numbers = [n.get("content") for n in record.get("identified_by", [])
               if n.get("type") == "Identifier" and "300312355" in _classes(n)]
    history = _notes(record, _NOTE_PROVENANCE)
    plain = rijks_plain(history[0]) if history else None
    steps = rijks_steps(plain)
    credit = _notes(record, _NOTE_CREDIT)
    made, made_words = rijks_made(record)
    return ({"object_id": str(record["id"]).rsplit("/", 1)[-1], "institution": "Rijksmuseum",
             "accession_number": _text(numbers[0]) if numbers else None, "title": rijks_title(record),
             "artist_names": rijks_makers(record), **rijks_size(record, counts),
             "dimensions": " | ".join(_notes(record, _NOTE_SIZE)) or None,
             "end_year": made, "made_verbatim": made_words,
             "acquisition_year": rijks_acquired(steps, credit, counts),
             "acquisition_verbatim": " | ".join(credit) or None, "provenance_text": plain},
            [rijks_step(i, step) for i, step in enumerate(steps, 1)])


# Joconde ------------------------------------------------------------------------------------

_NUM = r"(\d+(?:[.,]\d+)?)"
_UNIT = r"(?:\s*(cm|mm|m)\b\.?)?"
_LEAD_H = r"(?:Hauteur|hauteur|Haut\.?|H|h)"
_LEAD_W = r"(?:Largeur|largeur|Larg\.?|Longueur|longueur|Long\.?|La|Lo|L|l)"
_WORDS = r"((?:(?!Larg|larg|\bx\b)[^\d;]){0,45}?)"
#: A number that a cross joins to the next one belongs to a pair: "Hauteur x Largeur : 80 x 60 cm".
_ALONE = r"(?![.,]?\d)(?!\s*[x×X]\s*\d)(?!\s+en\b)"
#: One measure: a label before a number, a number before a label, or two numbers with a cross.
_MEASURE = re.compile(
    r"(?<![A-Za-zÀ-ÿ])(?:(?P<h>" + _LEAD_H + r")(?![A-Za-zÀ-ÿ'])" + _WORDS + _NUM + _ALONE + _UNIT
    + r"|(?P<w>" + _LEAD_W + r")(?![A-Za-zÀ-ÿ'])" + _WORDS + _NUM + _ALONE + _UNIT
    + r")"
    + r"|" + _NUM + r"\s*[x×X]\s*" + _NUM + r"(?:\s*[x×X]\s*\d+(?:[.,]\d+)?)?" + _UNIT
    + r"|" + _NUM + _UNIT + r"\s*(?P<after>[HLl])(?![A-Za-zÀ-ÿ.])")
_OTHER_UNIT = re.compile(r"(?i)\b(?:pouces?|pieds?|inch(?:es)?|lignes?)\b")
_DIAMETER = re.compile(r"(?i)\bdiam|\bD\.?\s*\d")
_FREE_OF_FRAME = re.compile(r"(?i)\b(?:sans|hors)\s+(?:le\s+)?cadre\b|\bpas de cadre\b|\bsans\s+montage\b")
_FRAME_PHRASE = re.compile(r"(?i)^\s*(?:dimensions\s+)?(?:sans|hors|avec)\s+(?:le\s+)?cadre\s*$|^\s*pas de cadre\s*$")
_DEPTH = re.compile(r"(?i)^\s*(?:E|Ep|Ép|P|Pr|Prof|Epaisseur|Épaisseur|Profondeur|VOLUM|Vol|TAIL)\b")
_LAST_BRACKET = re.compile(r"\([^()]*\)\s*$")
_FRAME = re.compile(r"(?i)\bcadre\b|\bencadr|\bhors[- ]tout\b|\bmontage\b|\bmarges?\b")
#: "65, 5 H": a decimal broken by a space cannot be told from two numbers.
_BROKEN_DECIMAL = re.compile(r"\d[.,]\s+\d")
#: Joconde's numbered size codes. H2 and H3 are nearly always the larger size, perhaps the framed
#: one, but nothing defines them, so a size so coded is not read.
_NUMBERED_CODE = re.compile(r"\d\s*[HL][2-9]\b")
_UNIT_WORD = re.compile(r"\b(cm|mm|m|mètres?)\b")
_UNIT_CM = {"cm": 1.0, "mm": 0.1, "m": 100.0, "mètre": 100.0, "mètres": 100.0}


def _number(text: str) -> float:
    return float(text.replace(",", "."))


def _measures(text: str) -> list[dict[str, Any]]:
    """Each side in order, with its unit if stated and where it stands in the text."""
    out: list[dict[str, Any]] = []
    for hit in _MEASURE.finditer(text):
        g = hit.groups()
        if hit.group("h"):
            out.append({"side": "h", "value": _number(g[2]), "unit": g[3], "words": g[1],
                        "start": hit.start(), "end": hit.end()})
        elif hit.group("w"):
            out.append({"side": "w", "value": _number(g[6]), "unit": g[7], "words": g[5],
                        "start": hit.start(), "end": hit.end()})
        elif hit.group("after"):
            out.append({"side": "h" if hit.group("after") == "H" else "w", "value": _number(g[11]), "unit": g[12],
                        "words": "", "start": hit.start(), "end": hit.end()})
        else:
            out.append({"side": "pair", "value": (_number(g[8]), _number(g[9])), "unit": g[10], "words": "",
                        "start": hit.start(), "end": hit.end()})
    return out


def _pairs(measures: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """Height and width beside each other. Any other side is passed over, except a third side right
    after a pair with no frame named: "H. 72,3, l. 2,5, L. 59" does not say which width is which."""
    pairs, i = [], 0
    while i < len(measures):
        one = measures[i]
        if one["side"] == "pair":
            pairs.append({"h": one["value"][0], "w": one["value"][1], "units": [one["unit"]], "words": [one["words"]],
                          "start": one["start"], "end": one["end"]})
            i += 1
        elif i + 1 < len(measures) and {one["side"], measures[i + 1]["side"]} == {"h", "w"}:
            two = measures[i + 1]
            h, w = (one, two) if one["side"] == "h" else (two, one)
            third = measures[i + 2] if i + 2 < len(measures) else None
            fourth = measures[i + 3] if i + 3 < len(measures) else None
            lone = third is not None and third["side"] in ("h", "w") and not (
                fourth is not None and {third["side"], fourth["side"]} == {"h", "w"})
            pairs.append({"h": h["value"], "w": w["value"], "units": [one["unit"], two["unit"]],
                          "words": [one["words"], two["words"]], "start": one["start"], "end": two["end"],
                          "third_side": lone and not _FRAME.search(text[two["end"]:third["end"]])})
            i += 2
        else:
            i += 1
    return pairs


def _frame_state(text: str, pair: Mapping[str, Any], previous_end: int, next_start: int) -> Optional[str]:
    """``free``, ``framed`` or None, from the words inside the pair and in its stretch of the text."""
    before = text[previous_end:pair["start"]].rsplit(";", 1)[-1]
    first, *rest = text[pair["end"]:next_start].split(";")
    after = [first]
    for piece in rest:  # a depth, or a bare phrase about the frame, still closes this size
        if _FRAME_PHRASE.match(piece):
            after.append(piece)
        elif _DEPTH.match(piece):
            after += _LAST_BRACKET.findall(piece)  # "E. 4 cm (Hors tout)"; not "E. avec cadre 4"
        else:
            break
    near = " ".join([before, *pair["words"], text[pair["start"]:pair["end"]], *after])
    if _FREE_OF_FRAME.search(near):
        return "free"
    return "framed" if _FRAME.search(near) else None


def joconde_size(text: Optional[str], counts: collections.Counter) -> dict[str, Optional[str]]:
    """Height and width from Mesures, without a frame. The field has no fixed form. A form this does
    not know, or a size it cannot place, stays blank and counted."""
    out: dict[str, Optional[str]] = {"height_cm": None, "width_cm": None, "size_basis": None}
    field = (text or "").replace(" ", " ").strip()
    if not field:
        counts["joconde_size_blank"] += 1
        return out
    if _OTHER_UNIT.search(field):
        counts["joconde_size_other_unit"] += 1
        return out
    if _BROKEN_DECIMAL.search(field):
        counts["joconde_size_broken_decimal"] += 1
        return out
    if _NUMBERED_CODE.search(field):
        counts["joconde_size_numbered_code"] += 1
        return out
    pairs = _pairs(_measures(field), field)
    if not pairs:
        counts["joconde_size_diameter_only" if _DIAMETER.search(field) else "joconde_size_unread"] += 1
        return out
    states = [_frame_state(field, p, pairs[i - 1]["end"] if i else 0,
                           pairs[i + 1]["start"] if i + 1 < len(pairs) else len(field))
              for i, p in enumerate(pairs)]
    chosen = ([p for p, s in zip(pairs, states) if s == "free"] or [p for p, s in zip(pairs, states) if s is None])
    if not chosen:
        counts["joconde_size_only_framed"] += 1
        return out
    read: list[tuple[float, float, Optional[str]]] = []
    field_unit = {w for w in _UNIT_WORD.findall(field)}
    for pair in chosen:
        units = {u for u in pair["units"] if u} or {u for w in pair["words"] for u in _UNIT_WORD.findall(w)}
        if not units and len(field_unit) == 1:
            units = set(field_unit)
        if len(units) > 1:
            counts["joconde_size_mixed_units"] += 1
            return out
        unit = next(iter(units), None)
        factor = _UNIT_CM[unit] if unit else 1.0
        read.append((pair["h"] * factor, pair["w"] * factor, unit))
    if len({(round(h, 2), round(w, 2)) for h, w, _ in read}) > 1 or any(p.get("third_side") for p in chosen):
        counts["joconde_size_several"] += 1
        return out
    height, width, unit = read[0]
    if unit is None and not (SMALLEST_UNSTATED_CM <= min(height, width) and max(height, width) <= LARGEST_CM):
        counts["joconde_size_no_unit_out_of_range"] += 1
        return out
    if not (SMALLEST_STATED_CM <= min(height, width) and max(height, width) <= LARGEST_CM):  # "H. en m 54"
        counts["joconde_size_out_of_range"] += 1
        return out
    counts["joconde_size_read" if unit else "joconde_size_read_no_unit"] += 1
    out["height_cm"], out["width_cm"] = f"{round(height, 2):g}", f"{round(width, 2):g}"
    out["size_basis"] = UNSTATED if unit is None else CM_STATED if unit == "cm" else CONVERTED
    return out


_PERIOD = re.compile(r"^(?:(\d)(?:er|ère|re|e|ème)\s+(quart|moitié|tiers)\s+(?:du\s+)?)?(\d{1,2})(?:er|e|ème)\s+siècle$")
_PERIOD_AFTER = re.compile(r"^(\d{1,2})(?:er|e|ème)\s+siècle\s+\((\d)(?:er|ère|re|e|ème)\s+(quart|moitié|tiers)\)$")
_SHARE = {"quart": 25, "moitié": 50, "tiers": 33}
_NOT_A_LATEST_YEAR = re.compile(r"(?i)apr[eè]s|postérieur|dates? de l.auteur")


def _period_end(piece: str) -> Optional[int]:
    """The last year of "4e quart 19e siècle" or "17e siècle (1ère moitié)"; None for any other form."""
    text = piece.strip().lower()
    after = _PERIOD_AFTER.match(text)
    if after is not None:
        century, count, share = int(after.group(1)), int(after.group(2)), after.group(3)
    else:
        hit = _PERIOD.match(text)
        if hit is None:
            return None
        century = int(hit.group(3))
        if hit.group(2) is None:
            return century * 100
        count, share = int(hit.group(1)), hit.group(2)
    return (century - 1) * 100 + min(100, _SHARE[share] * count)


def joconde_made(year_text: Optional[str], period: Optional[str],
                 counts: collections.Counter) -> Optional[int]:
    """The latest year given: from the year field, else the last year of the period. A period of
    which any piece cannot be read gives nothing, since its latest year is then unknown. A year that
    is only a lower limit, or the artist's own dates, is no latest year of making."""
    text = year_text or ""
    if text.strip() and not _NOT_A_LATEST_YEAR.search(text):
        years =[int(y) for y in _ANY_YEAR.findall(text)]
        short = [(int(a), int(a[:2] + b)) for a, b in re.findall(r"(?<!\d)(1\d{3})\s*[-/]\s*(\d{2})(?![\d/])", text)]
        years += [end for start, end in short if end > start]
        if years:
            counts["joconde_made_from_year"] += 1
            return max(years)
    pieces = [p for p in (period or "").split(";") if p.strip()]
    if not pieces:
        counts["joconde_made_blank" if not text.strip() else "joconde_made_unread"] += 1
        return None
    ends = [_period_end(p) for p in pieces]
    if None in ends:
        counts["joconde_made_unread"] += 1
        return None
    counts["joconde_made_from_period"] += 1
    return max(ends)  # type: ignore[type-var]


_UNKNOWN = re.compile(r"(?i)^\s*(?:date d.acquisition\s+)?inconnue?\s*\.?$|^\s*date d.acquisition inconnue|^\s*\?+\s*$")
_ENTRY = re.compile(r"(?i)entrée")
_INVENTORY = re.compile(r"(?i)inscri|inventaire|affect|class")
_SPAN = re.compile(r"(?i)\bentre\b|\d\s+(?:à|ou|et)\s+\d")
_AFTER = re.compile(r"(?i)\baprès\b|\bpostérieur")
_MONTH_FORM = re.compile(r"(?<!\d)(\d{4})/(\d{1,2})(?![\d/])")


def joconde_deposit_years(place: Optional[str], date: Optional[str]) -> set[int]:
    """The years of a deposit, when the row is held on deposit."""
    if not (place or "").strip().lower().startswith("dépôt"):
        return set()
    return {int(y) for y in _ANY_YEAR.findall(date or "")}


def joconde_acquired(text: Optional[str], counts: collections.Counter,
                     deposit_years: Iterable[int] = ()) -> Optional[int]:
    """The year of acquisition. A plain or labelled date wins over a date of entry, and that over
    an inventory date. A date that is only a lower limit, or a span, gives no year. A year that is
    also the row's deposit year is an upper limit: it shows the work was held by then, like "avant
    1896", so it stands up to 1945 and gives no year after, when it could only mislead."""
    field = (text or "").strip()
    if not field:
        counts["joconde_acquisition_blank"] += 1
        return None
    if _UNKNOWN.search(field):
        counts["joconde_acquisition_stated_unknown"] += 1
        return None
    groups: dict[str, set[int]] = {"plain": set(), "entry": set(), "inventory": set()}
    for piece in field.split(";"):
        if _AFTER.search(piece):
            counts["joconde_acquisition_after_a_year"] += 1
            return None
        years = {int(y) for y in _ANY_YEAR.findall(piece)}
        months = _MONTH_FORM.search(piece)
        if (months and int(months.group(2)) > 12) or (len(years) > 1 or (years and _SPAN.search(piece))):
            counts["joconde_acquisition_span"] += 1
            return None
        kind = "entry" if _ENTRY.search(piece) else "inventory" if _INVENTORY.search(piece) else "plain"
        groups[kind] |= years
    for kind in ("plain", "entry", "inventory"):
        if len(groups[kind]) > 1:
            counts["joconde_acquisition_span"] += 1
            return None
        if groups[kind]:
            year = next(iter(groups[kind]))
            if year in set(deposit_years) and year > 1945:
                counts["joconde_acquisition_deposit"] += 1
                return None
            counts[f"joconde_acquisition_read_{kind}"] += 1
            return year
    counts["joconde_acquisition_unread"] += 1
    return None


_NOT_A_HOLDER = re.compile(r"(?i)inconnu|ancien fonds|non renseign|^\s*\?")
#: The source says no holder is known, and only that: dates and one place may follow. "Date d'entrée
#: inconnue", "ancien fonds" or "Collection Dupont inconnue" do not say it.
_HOLDER_UNKNOWN = re.compile(r"^\s*(?i:(?:collection(?:\s+(?:privée|particulière))?,?\s+|provenance\s+|origine\s+)inconnue?)"
                             r"[\s,.\d]*(?:[A-ZÀ-Ý][\w'-]*)?\s*$")
_LOST = re.compile(r"(?i)\bdisparu(?!.*\b(?:retrouvé|chez|acquis|vendu))")


def joconde_holder_unknown(piece: str, body: str) -> bool:
    """Does the source say no holder is known? A bracket beside it counts only if it says the work
    was lost: any other may name the holder."""
    return bool(_HOLDER_UNKNOWN.search(body)) and (body.strip() == piece.strip() or bool(_LOST.search(piece)))


def joconde_steps(text: Optional[str]) -> list[dict[str, Any]]:
    """Ancienne_appartenance names former owners, one per piece, so each step is one holder. Words
    that say otherwise count only outside brackets: "acquis à une date inconnue" keeps its holder."""
    out = []
    for i, piece in enumerate((p.strip() for p in (text or "").split(";") if p.strip()), 1):
        step = read_step(i, piece, paren_years=True)
        body = outside_asides(piece)
        if not _NOT_A_HOLDER.search(piece):
            step |= {"party_name": piece[:200], "party_role": "owner"}
        elif not _NOT_A_HOLDER.search(body):
            step["event_type"] = HOLDING
        elif not joconde_holder_unknown(piece, body):
            step["event_type"] = UNREAD
        out.append(step)
    return out


def joconde_ownership(former: Optional[str], history: Optional[str]) -> Optional[str]:
    parts = [f"{label} : {value}" for label, value in (("Ancienne appartenance", former), ("Historique", history))
             if value]
    return "\n".join(parts) or None


def read_joconde_row(row: Mapping[str, str], counts: collections.Counter) -> Optional[Reading]:
    """A row of the painting domain, or None."""
    domains = [d.strip().lower() for d in row["Domaine"].split(";")]
    if JOCONDE_DOMAIN not in domains:
        counts["joconde_left_out_not_painting_domain"] += 1
        if re.search(r"(?i)tableau|peinture", row["Denomination"]):
            counts["joconde_left_out_named_tableau_or_peinture_outside_the_domain"] += 1
        return None
    reference = row["Reference"].strip()
    museum = _text(row["Nom_officiel_musee"])
    if museum is None:
        counts["joconde_left_out_no_museum"] += 1
        return None
    place = _text(row["Ville"])
    former, history = _text(row["Ancienne_appartenance"]), _text(row["Historique"])
    made = joconde_made(row["Millesime_de_creation"], row["Periode_de_creation"], counts)
    return ({"object_id": reference, "institution": f"{museum}, {place}" if place else museum,
             "accession_number": _text(row["Numero_inventaire"]), "title": _text(row["Titre"]),
             "artist_names": [a.strip() for a in row["Auteur"].split(";") if a.strip()],
             **joconde_size(row["Mesures"], counts), "dimensions": _text(row["Mesures"]),
             "end_year": made,
             "made_verbatim": " | ".join(v for v in (_text(row["Millesime_de_creation"]),
                                                     _text(row["Periode_de_creation"])) if v) or None,
             "acquisition_year": joconde_acquired(
                 row["Date_d_acquisition"], counts, joconde_deposit_years(row["Lieu_de_depot"], row["Date_de_depot"])),
             "acquisition_verbatim": _text(row["Date_d_acquisition"]),
             "provenance_text": joconde_ownership(former, history)}, joconde_steps(former))


class _Chunks(io.RawIOBase):
    """Pieces of bytes as a file, so a text reader can run over them without holding them all."""

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self.chunks, self.left = iter(chunks), b""

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        while not self.left:
            try:
                self.left = next(self.chunks)
            except StopIteration:
                return 0
        size = min(len(buffer), len(self.left))
        buffer[:size], self.left = self.left[:size], self.left[size:]
        return size


def joconde_rows(chunks: Iterable[bytes], counts: collections.Counter) -> Iterator[dict[str, str]]:
    """The rows of the table, read as a stream. A row of the wrong length is counted, not guessed."""
    csv.field_size_limit(1 << 24)  # one field runs to 36 KB, past csv's default of 128 KB only if it grows
    text = io.TextIOWrapper(io.BufferedReader(_Chunks(chunks), 1 << 20), encoding="utf-8", newline="")
    rows = csv.reader(text, delimiter="|", quotechar='"', strict=True)
    header = next(rows)
    for row in rows:
        counts["joconde_rows_read"] += 1
        if len(row) != len(header):
            counts["joconde_left_out_wrong_length"] += 1
            continue
        yield dict(zip(header, row))


def read_joconde(chunks: Iterable[bytes], counts: collections.Counter) -> Iterator[Reading]:
    for row in joconde_rows(chunks, counts):
        reading = read_joconde_row(row, counts)
        if reading is not None:
            yield reading
