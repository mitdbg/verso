"""The owner index: every person, firm or dealer named in the records, to search by name.

One row per written name per record, keeping the name as written, a normalised form, and the
record. Someone can start from a family or dealer name and find every record that names it.

Normalisation is conservative. Rows are grouped only by an identical written name, ignoring case and
accents and punctuation, so titles and firm words still tell names apart. Two forms that might be
one person are never merged: a form lists its possible variants as ``candidates``,
which are a suggestion for a person to judge. Rule ``name-norm-1`` comes from ``people_names``.

How a name was read is kept on each row, because it sets how far to trust it:

* ``field``: a name field of the source: a ledger party, a museum step's party.
* ``card line``: a line of the machine-read Presumed Owner field that looks like a name. Often a
  place or an artist.
* ``text``: found in free text by capitalisation, with no reader of sense. Often wrong.

No database, no network and no model.
"""
from __future__ import annotations

import collections
import json
import re
from typing import Any, Iterable, Iterator, NamedTuple, Optional

from okg.substrate.library.sources.document_versions import DocumentBlock, DocumentValue, DocumentVersion

from . import ownership, people_names
from .ownership import Record, Segment

ISSUED = ownership.ISSUED
GOUPIL = "laptop/sources-mosaic/out/records/goupil.jsonl"
#: The most candidates a name lists; the rest are only counted.
MOST_CANDIDATES = 20
#: A surname shared by more forms than this lists only forms whose forenames fit.
CROWDED_SURNAME = 40

_NAME_WORD = r"[A-ZÀ-Þ][\w'’-]+|[A-ZÀ-Þ]\."
_PARTICLE = r"(?:van der|van den|von der|de la|de|du|des|van|von|der|den|di|da|della|d['’])"
#: Two to five capitalised words, or an initial and a word, with particles between.
_RUN = re.compile(rf"(?<![\w.])(?:{_NAME_WORD})(?:[  ]+(?:{_PARTICLE}[  ]+)?(?:{_NAME_WORD})){{1,4}}", re.UNICODE)
_FIRM = re.compile(r"(?:Galerie|Gallery|Galeries|Kunsthandlung|Kunsthandel|Maison)\s+(?:[A-ZÀ-Þ][\w'’-]+\s?){1,3}"
                   r"|[A-ZÀ-Þ][\w'’-]+(?:\s[A-ZÀ-Þ][\w'’-]+)?\s(?:&|et)\s(?:Cie|Co|Sons|Fils|[A-ZÀ-Þ][\w'’-]+)")
#: "bought through Muhlmann": a single word after one of these, on a card's history line.
_CUE = re.compile(r"\b(?:from|through|by|von|durch|aus|of)\s+(?:Dr\.?\s+)?([A-ZÀ-Þ][\w'’-]{3,})", re.UNICODE)
#: Words that open a sentence or name a place or thing, not someone.
#: A Presumed Owner line that can be a name: capitalised words, with particles, and no digits.
_OWNER_WORD = r"(?:[A-ZÀ-Þ][\w.'’-]*|von|van|der|den|de|du|des|la|le|zu|und|et|&|f(?:ü|u)r)"
_OWNER_LINE = re.compile(rf"^(?:Coll\.?\s+|Slg\.?\s+)?{_OWNER_WORD}(?:[ ,.]+{_OWNER_WORD}){{0,6}}[ .,-]*$")
_LABEL_LIKE = re.compile(r"^M[EAH]\w*S\w*REMENTS|^AUTHOR|^MATERIAL|^SUBJECT|^(?:G[eo]rm|Gern)\w+$|^Holland|^Ministe|^modern$", re.I)
#: The fewest letters a name from a card line has.
_FEWEST_LETTERS = 4
_NOT_A_NAME = frozenset("""
le la les un une des du de au aux en dans par pour sur avec sous apres avant selon vers puis il elle ils elles ce cette
ces son sa ses leur mais sans comme chez entre lors ainsi depuis musee musees collection vente ventes salle hotel the a an
in on at to of from by with for and sold bought purchased given gift bequest his her their this that see cat exh no nos
mars avril mai juin juillet aout septembre octobre novembre decembre janvier fevrier january february march april june
july august september october november december paris berlin london new york munich munchen wien vienna amsterdam
france allemagne germany holland italy etat republique francais francaise national nationale nationaux office central
collecting point commission recuperation artistique goering linz hitler einsatzstab rosenberg reichsleiter louvre service
oeuvres oeuvre tableau tableaux peinture archives ministere historique bibliographie exposition catalogue inventaire
numero lien biens interets seconde guerre alt aussee arrival exit date condition repair record location house etudes documentation
frankfurt stuttgart wiesbaden offenbach salzburg poland russia kiew hungary austria germany marburg muenchen nurnberg bayreuth
cracow krakau budapest prague prag rome florence italy belgium brussels city capt lt major mfa ccp usfa err zone
""".split())


class Row(NamedTuple):
    written: str
    form: str  # the written name in plain letters, titles and firm words kept: rows group by this
    normalised: str
    kind: str
    role: Optional[str]
    record_kind: str
    ref: str
    found_in: str
    how: str
    year: Optional[int]


def _ascii(word: str) -> str:
    return people_names.strip_accents(word).lower().strip(".'’")


def names_in_text(text: str) -> Iterator[str]:
    """Names in free text, by capitalisation and nothing else: firm forms, then runs of words."""
    taken: list[tuple[int, int]] = []
    for pattern in (_FIRM, _RUN):
        for match in pattern.finditer(text):
            if any(a < match.end() and match.start() < b for a, b in taken):
                continue
            words = match.group(0).split()
            kept = list(words)
            while kept and _ascii(kept[0]) in _NOT_A_NAME:
                kept.pop(0)
            while kept and _ascii(kept[-1]) in _NOT_A_NAME:
                kept.pop()
            if pattern is _FIRM and len(kept) < len(words):
                continue  # "Biens et Intérêts": ordinary words joined by "et"
            if len(kept) >= 2 or pattern is _FIRM:
                taken.append((match.start(), match.end()))
                yield " ".join(kept).rstrip(".,;")


def owner_line(text: str) -> bool:
    """Can this Presumed Owner line be a name? Most lines of that field are the subject, a country,
    or a label read out of place. Words in lower case mean a description. An office such as
    Ministerpräsident is not a name to search by. Others get through, and each row says how it was read."""
    words = _ascii(text)
    return bool(_OWNER_LINE.match(text)) and not _LABEL_LIKE.match(text) and words not in _NOT_A_NAME \
        and sum(c.isalpha() for c in text) >= _FEWEST_LETTERS


def _rows_of(segment: Segment, record: Record, how: str, names: Iterable[str]) -> Iterator[Row]:
    for written in names:
        parts = people_names.parse_name(written)
        if parts is None or parts.placeholder or not parts.normalised:
            continue
        yield Row(parts.verbatim, " ".join(parts.tokens), parts.normalised, parts.kind, segment.role, record.kind, record.ref,
                  segment.found_in, how, segment.year)


def rows_of_record(record: Record) -> Iterator[Row]:
    for segment in record.segments:
        if record.kind == "ledger":
            yield from _rows_of(segment, record, "field", [segment.written or segment.text])
        elif record.kind == "museum":
            names = list(names_in_text(segment.text))
            yield from _rows_of(segment, record, "text", names)
        elif record.kind == "notice":
            yield from _rows_of(segment, record, "text", names_in_text(segment.text))
        elif segment.found_in == "Presumed Owner":
            yield from _rows_of(segment, record, "card line", [segment.text] if owner_line(segment.text) else [])
        else:
            names = list(names_in_text(segment.text))
            names += [m for m in _CUE.findall(segment.text) if _ascii(m) not in _NOT_A_NAME
                      and not any(m in n for n in names)]
            yield from _rows_of(segment, record, "text", names)


def party_rows(version: DocumentVersion) -> Iterator[Row]:
    """A museum step's named party, a field of the source, kept apart from text reading."""
    if not any(v.name == "museum_painting" for v in version.values):
        return
    record = Record("museum", version.entity.split(":", 1)[1], [])
    for value in version.values:
        if value.name == "ownership_event" and value.payload.get("party_name"):
            step = value.payload
            segment = Segment(str(step["party_name"]), f"step {step['sequence']}",
                              step.get("start_year") or step.get("end_year"), step.get("party_role"))
            yield from _rows_of(segment, record, "field", [segment.text])


def ruling_rows(version: DocumentVersion) -> Iterator[Row]:
    """Person and firm names read from a promoted restitution commission ruling."""
    for value in version.values:
        if value.name != "commission_ruling":
            continue
        excerpt = str(value.payload.get("excerpt_verbatim") or "").strip()
        if not excerpt:
            continue
        body = str(value.payload.get("body_code") or "ruling")
        ref = str(value.payload.get("ruling_id") or version.entity)
        record = Record("ruling", ref, [])
        segment = Segment(excerpt, f"ruling {body}")
        yield from _rows_of(segment, record, "ruling", names_in_text(excerpt))


def all_rows(versions: list[DocumentVersion], lines: Any, counts: collections.Counter) -> Iterator[Row]:
    for version in versions:
        yield from party_rows(version)
        yield from ruling_rows(version)
    for record in ownership.all_records(versions, lines, counts):
        yield from rows_of_record(record)
    for record in ownership.ledger_records(lines(GOUPIL)):
        yield from rows_of_record(record)


def _key(parts: people_names.NameParts) -> str:
    return people_names.fold(parts.surname_key) if parts.surname_key else ""


def candidates(forms: dict[str, str]) -> dict[str, list[str]]:
    """Each normalised form -> other forms that may be the same person or firm: the same folded
    surname, of the same kind, and forenames that do not contradict. Never a merge. Each form comes
    with a written name, as a form has lost the comma that tells surname from forename."""
    parsed = {form: people_names.parse_name(written) for form, written in forms.items()}
    buckets: dict[str, list[str]] = collections.defaultdict(list)
    for form, parts in parsed.items():
        if parts is not None and _key(parts):
            buckets[_key(parts)].append(form)
    out: dict[str, list[str]] = {}
    for bucket in buckets.values():
        if len(bucket) < 2:
            continue
        crowded = len(bucket) > CROWDED_SURNAME
        by_initial: dict[str, list[str]] = collections.defaultdict(list)
        for form in bucket:
            by_initial["".join(parsed[form].initials)[:1]].append(form)
        for form in bucket:
            a = parsed[form]
            near = []
            for other in by_initial["".join(a.initials)[:1]] if crowded else bucket:
                if other == form:
                    continue
                b = parsed[other]
                if a.kind != b.kind and "unknown" not in (a.kind, b.kind):
                    continue
                relation = people_names.forename_relation(a, b)
                if relation in ("agrees", "initial") or (relation == "unknown" and not crowded):
                    near.append(other)
            if near:
                out[form] = sorted(near)
    return out


def owner_versions(versions: list[DocumentVersion], lines: Any, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per form, so Jr and Sr, Mr and Mrs, a firm and a surname stay apart: its written
    forms, its normalised form, its candidates, and every row."""
    grouped: dict[str, list[Row]] = collections.defaultdict(list)
    seen: set[Row] = set()
    for row in all_rows(versions, lines, counts):
        if row in seen:
            continue
        seen.add(row)
        grouped[row.form].append(row)
        counts[f"owner_rows_{row.record_kind}_{row.how}".replace(" ", "_")] += 1
    near = candidates({form: rows[0].written for form, rows in grouped.items()})
    for form in sorted(grouped):
        rows = sorted(grouped[form], key=lambda r: (r.record_kind, r.ref, r.found_in, r.written))
        written = collections.Counter(r.written for r in rows)
        listed = near.get(form, [])
        counts["owner_names"] += 1
        counts["owner_rows"] += len(rows)
        body = "\n".join(json.dumps(r._asdict(), ensure_ascii=False, sort_keys=True) for r in rows)
        yield DocumentVersion(
            entity=f"owner:{form}", family="owner-index", version="owner-index", issued_at=ISSUED,
            doc_kind="owner_name", title=form[:300],
            blocks=[DocumentBlock("rows", "rows", body, {})],
            values=[DocumentValue(key="name", name="owner_name", payload={
                "form": form, "normalised": rows[0].normalised, "normalised_by": people_names.RULE, "kind": rows[0].kind,
                "written_forms": json.dumps(written.most_common(), ensure_ascii=False),
                "records": len({(r.record_kind, r.ref) for r in rows}),
                "candidates": json.dumps(listed[:MOST_CANDIDATES], ensure_ascii=False),
                "candidates_left_out": max(0, len(listed) - MOST_CANDIDATES),
                "candidates_mean": "may be the same name; nothing here has been merged"})])
