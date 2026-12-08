"""Read museum open data into records: Mia, MoMA, the National Gallery of Art and Tate from their
GitHub releases, five Smithsonian units, and Yale's LUX objects. No database and no network.

Each record is one version under its own entity, named by its source: ``mia:<id>``, ``moma:<id>``,
``nga:<id>``, ``tate:<id>``, ``smithsonian:<id>`` and ``yale:<id>``. The value names are the
source's own (``mia_object``, ``moma_artwork``, ``nga_object``, ``tate_artwork``,
``smithsonian_record``, ``yale_object``), so the owner index, the ownership records, loss
matching, the pack and the export read none of them.

A record keeps the source's fields as written: a table's non-empty cells under its own column
names, a JSON record's fields with lists and objects as JSON text. Each also holds its stable id,
the file it came from, and the licence wording of its folder's ``NOTE.md`` as ``terms_note``.
Ownership history stays where the source gives it: NGA's ``provenancetext``, Mia's
``provenance``, the Smithsonian notes labelled Provenance, and Yale's Provenance statements, each
also copied to ``provenance_verbatim``. MoMA and Tate publish none.

Every row or file is counted as used or left out by a named reason.

* Mia: the tarball holds most objects twice, once in the folder its readme names
  (``objects/<id // 1000>/<id>.json``) and once in ``objects/124`` or another folder. The copies
  differ and nothing says which is newer, so each copy is its own version under the one entity,
  its family naming the file, and ``copy_place`` says whether it is in its own folder. A file
  that is empty or holds only a number is left out and counted.
* NGA: an object carries its people from ``objects_constituents.csv`` joined to
  ``constituents.csv``, in the file's order, as ``constituents``.
* Tate: a work carries its artist's row from ``artist_data.csv`` as ``artist_record``.
* Smithsonian: each unit's ``index.txt`` lists the files fetched; each file is checked against it
  and gives its source URL.
* Yale: ``ids.txt`` lists the ids asked for; the fetch stopped early, so the ids not fetched are
  counted.
"""
from __future__ import annotations

import collections
import csv
import io
import json
import re
import sys
import tarfile
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

#: When the files were fetched, from each folder's NOTE.md.
ISSUED = "2026-11-06T00:00:00Z"
GITHUB = "records/museums_github"
MIA_TAR = f"{GITHUB}/mia/collection-main.tar.gz"
#: ``Artworks.csv`` beside it is a git-LFS pointer, not the table, and is not read.
MOMA_TABLE = f"{GITHUB}/moma/Artworks.real.csv"
NGA_OBJECTS = f"{GITHUB}/nga/objects.csv"
NGA_LINKS = f"{GITHUB}/nga/objects_constituents.csv"
NGA_PEOPLE = f"{GITHUB}/nga/constituents.csv"
TATE_WORKS = f"{GITHUB}/tate/artwork_data.csv"
TATE_ARTISTS = f"{GITHUB}/tate/artist_data.csv"
SMITHSONIAN = "records/smithsonian"
UNITS = ("fsg", "hmsg", "nmafa", "npg", "saam")
YALE_OBJECTS = "records/yale_lux/obj"
YALE_IDS = "records/yale_lux/ids.txt"
NOTES = {"github": f"{GITHUB}/NOTE.md", "smithsonian": f"{SMITHSONIAN}/NOTE.md", "yale": "records/yale_lux/NOTE.md"}
#: The value names, one per source. None is a name any other reader or check selects on.
KINDS = {"mia": "mia_object", "moma": "moma_artwork", "nga": "nga_object", "tate": "tate_artwork",
         "smithsonian": "smithsonian_record", "yale": "yale_object"}
#: Labels under which a Smithsonian note or a Yale statement is ownership history.
SMITHSONIAN_HISTORY = "Provenance"
SMITHSONIAN_OWNERS = "Previous custodian or owner"
YALE_HISTORY = ("Provenance", "Provenance Statement")


class MuseumDataError(ValueError):
    """A file that cannot be read as this module expects."""


def files(root: Path) -> list[tuple[str, Path]]:
    """Every file these readers read, by the key its hash goes under."""
    names = [MIA_TAR, MOMA_TABLE, NGA_OBJECTS, NGA_LINKS, NGA_PEOPLE, TATE_WORKS, TATE_ARTISTS, *NOTES.values(), YALE_IDS,
             *(f"{SMITHSONIAN}/{unit}/index.txt" for unit in UNITS)]
    out = [(name, root / name) for name in names]
    for unit in UNITS:
        out += [(f"{SMITHSONIAN}/{unit}/{p.name}", p) for p in sorted((root / SMITHSONIAN / unit).glob("*.txt")) if p.name != "index.txt"]
    return out + [(f"{YALE_OBJECTS}/{p.name}", p) for p in sorted((root / YALE_OBJECTS).glob("*.json.gz"))]


def terms_note(text: str, key: str) -> str:
    """The licence wording line of a folder's NOTE.md, as written."""
    found = re.search(r"^Licence wording:\s*(.+)$", text, re.M)
    if found is None:
        raise MuseumDataError(f"{key} has no 'Licence wording:' line")
    return found.group(1).strip()


def table(chunks: Iterable[bytes], key: str) -> tuple[list[str], Iterator[list[str]]]:
    """(header, rows) of a UTF-8 CSV file that arrives in pieces. A cell may run over lines. A row
    whose width is not the header's stops the read."""
    csv.field_size_limit(min(sys.maxsize, 1 << 30))

    def lines() -> Iterator[str]:
        rest = b""
        for chunk in chunks:
            parts = (rest + chunk).split(b"\n")
            rest = parts.pop()
            for part in parts:
                yield part.decode("utf-8") + "\n"
        if rest:
            yield rest.decode("utf-8")

    reader = csv.reader(lines())
    head = next(reader, None)
    if head is None:
        raise MuseumDataError(f"{key} has no header")
    head[0] = head[0].lstrip("﻿")

    def rows() -> Iterator[list[str]]:
        for row in reader:
            if len(row) != len(head):
                raise MuseumDataError(f"{key}: a row of {len(row)} cells under {len(head)} columns")
            yield row
    return head, rows()


def cells(head: list[str], row: list[str]) -> dict[str, str]:
    """The non-empty cells of a row, under their column names, as written."""
    return {name: value for name, value in zip(head, row) if value != ""}


def as_text(value: Any) -> Any:
    """A JSON field as it is stored: text, a number or true/false as is; a list or an object as JSON text."""
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return value


Record = tuple[str, str, str, str, dict[str, Any]]


def _record(source: str, record_id: str, family: str, title: Optional[str], payload: dict[str, Any], note: str, file: str) -> Record:
    return (f"{source}:{record_id}", family, (title or "").strip() or record_id, KINDS[source],
            {**payload, "record_id": record_id, "source_file": file, "terms_note": note})


def mia_records(data: bytes, note: str, counts: collections.Counter) -> Iterator[Record]:
    """Each object file of the Mia tarball, every copy. Members that are not object files are counted."""
    ids: set[str] = set()
    own: set[str] = set()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar:
            parts = member.name.split("/")
            if len(parts) < 3 or parts[1] != "objects" or member.isdir():
                counts["mia_tar_members_not_object_files"] += 1
                continue
            counts["mia_object_files_read"] += 1
            name = parts[-1]
            stem = name[:-len(".json")] if name.endswith(".json") else ""
            if len(parts) != 4 or not member.isfile() or not stem.isdigit():
                counts["mia_files_left_out_not_named_by_an_id"] += 1
                continue
            body = tar.extractfile(member).read()
            if not body.strip():
                counts["mia_files_left_out_empty"] += 1
                continue
            try:
                found = json.loads(body)
            except ValueError:
                counts["mia_files_left_out_not_json"] += 1
                continue
            if not isinstance(found, dict):
                counts["mia_files_left_out_a_number_only" if isinstance(found, int) else "mia_files_left_out_not_an_object"] += 1
                continue
            folder = parts[2]
            in_own = folder == str(int(stem) // 1000)
            written = str(found.get("id", "")).rsplit("/", 1)[-1]
            counts["mia_files_id_differs_from_file_name"] += 0 if written == stem else 1
            counts["mia_object"] += 1
            counts["mia_object_in_own_folder" if in_own else "mia_object_in_other_folder"] += 1
            counts["mia_with_ownership_text"] += 1 if found.get("provenance") else 0
            ids.add(stem)
            if in_own:
                own.add(stem)
            path = f"objects/{folder}/{name}"
            payload = {key: as_text(value) for key, value in found.items()}
            payload |= {"object_id": stem, "copy_place": "own_folder" if in_own else "other_folder",
                        "provenance_verbatim": found.get("provenance") or None}
            yield _record("mia", stem, f"file:{path}", found.get("title"), payload, note, f"{MIA_TAR}:{path}")
    counts["mia_objects_distinct"] = len(ids)
    counts["mia_objects_with_no_copy_in_own_folder"] = len(ids - own)


def moma_records(chunks: Iterable[bytes], note: str, counts: collections.Counter) -> Iterator[Record]:
    head, rows = table(chunks, MOMA_TABLE)
    seen: set[str] = set()
    for row in rows:
        counts["moma_rows_read"] += 1
        found = cells(head, row)
        object_id = found.get("ObjectID")
        if not object_id:
            counts["moma_rows_left_out_no_object_id"] += 1
            continue
        if object_id in seen:
            counts["moma_rows_left_out_repeated_object_id"] += 1
            continue
        seen.add(object_id)
        counts["moma_artwork"] += 1
        yield _record("moma", object_id, "record", found.get("Title"), found, note, MOMA_TABLE)


def tate_records(artists: Iterable[bytes], works: Iterable[bytes], note: str, counts: collections.Counter) -> Iterator[Record]:
    head, rows = table(artists, TATE_ARTISTS)
    people: dict[str, dict[str, str]] = {}
    for row in rows:
        counts["tate_artist_rows_read"] += 1
        found = cells(head, row)
        if not found.get("id") or found["id"] in people:
            raise MuseumDataError(f"{TATE_ARTISTS}: an artist row with no id or a repeated one")
        people[found["id"]] = found
    named: set[str] = set()
    head, rows = table(works, TATE_WORKS)
    seen: set[str] = set()
    for row in rows:
        counts["tate_rows_read"] += 1
        found = cells(head, row)
        work_id = found.get("id")
        if not work_id:
            counts["tate_rows_left_out_no_id"] += 1
            continue
        if work_id in seen:
            counts["tate_rows_left_out_repeated_id"] += 1
            continue
        seen.add(work_id)
        artist = people.get(found.get("artistId", ""))
        if artist is None:
            counts["tate_artworks_artist_not_in_artist_table"] += 1
        else:
            named.add(found["artistId"])
            found["artist_record"] = json.dumps(artist, ensure_ascii=False)
        counts["tate_artwork"] += 1
        yield _record("tate", work_id, "record", found.get("title"), found, note, TATE_WORKS)
    counts["tate_artist_rows_used"] = len(named)
    counts["tate_artist_rows_named_by_no_artwork"] = len(people) - len(named)


def nga_records(people_file: Iterable[bytes], links_file: Iterable[bytes], objects_file: Iterable[bytes], note: str,
                counts: collections.Counter) -> Iterator[Record]:
    head, rows = table(people_file, NGA_PEOPLE)
    people: dict[str, dict[str, str]] = {}
    for row in rows:
        counts["nga_constituent_rows_read"] += 1
        found = cells(head, row)
        if not found.get("constituentid") or found["constituentid"] in people:
            raise MuseumDataError(f"{NGA_PEOPLE}: a row with no constituentid or a repeated one")
        people[found["constituentid"]] = found
    link_head, rows = table(links_file, NGA_LINKS)
    at = link_head.index("objectid")
    links: dict[str, list[tuple[str, ...]]] = collections.defaultdict(list)
    for row in rows:
        counts["nga_object_constituent_rows_read"] += 1
        links[row[at]].append(tuple(row))
    named: set[str] = set()
    head, rows = table(objects_file, NGA_OBJECTS)
    seen: set[str] = set()
    for row in rows:
        counts["nga_object_rows_read"] += 1
        found = cells(head, row)
        object_id = found.get("objectid")
        if not object_id:
            counts["nga_object_rows_left_out_no_id"] += 1
            continue
        if object_id in seen:
            counts["nga_object_rows_left_out_repeated_id"] += 1
            continue
        seen.add(object_id)
        joined = []
        for link in links.pop(object_id, []):
            step = cells(link_head, list(link))
            person = people.get(step.get("constituentid", ""))
            if person is None:
                counts["nga_object_constituent_rows_left_out_constituent_not_in_table"] += 1
                continue
            named.add(step["constituentid"])
            counts["nga_object_constituent_rows_used"] += 1
            joined.append({**step, "constituent": person})
        if joined:
            found["constituents"] = json.dumps(joined, ensure_ascii=False)
        found["provenance_verbatim"] = found.get("provenancetext")
        counts["nga_with_ownership_text"] += 1 if found.get("provenancetext") else 0
        counts["nga_object"] += 1
        yield _record("nga", object_id, "record", found.get("title"), found, note, NGA_OBJECTS)
    counts["nga_object_constituent_rows_left_out_object_not_in_table"] = sum(len(v) for v in links.values())
    counts["nga_constituent_rows_used"] = len(named)
    counts["nga_constituent_rows_named_by_no_object"] = len(people) - len(named)


def _notes(freetext: Mapping[str, Any], label: str) -> list[str]:
    return [str(n.get("content")) for n in freetext.get("notes") or [] if n.get("label") == label and n.get("content")]


def smithsonian_records(units: Iterable[tuple[str, str, list[tuple[str, Callable[[], bytes]]]]], note: str,
                        counts: collections.Counter) -> Iterator[Record]:
    """``units`` gives, per unit, its index text and each held file: its name and how to read its bytes."""
    seen: set[str] = set()
    for unit, index, held in units:
        listed = {url.rsplit("/", 1)[-1]: url for url in (line.strip() for line in index.splitlines()) if url}
        counts["smithsonian_index_lines"] += len(listed)
        names = {name for name, _ in held}
        counts["smithsonian_listed_files_not_held"] += len(set(listed) - names)
        for name, load in held:
            data = load()
            counts["smithsonian_files_read"] += 1
            if name not in listed:
                counts["smithsonian_files_held_not_listed"] += 1
            for line in data.decode("utf-8").splitlines():
                if not line.strip():
                    counts["smithsonian_blank_lines"] += 1
                    continue
                counts["smithsonian_rows_read"] += 1
                row = json.loads(line)
                record_id = str(row.get("id") or "")
                if not record_id:
                    counts["smithsonian_rows_left_out_no_id"] += 1
                    continue
                if record_id in seen:
                    counts["smithsonian_rows_left_out_repeated_id"] += 1
                    continue
                seen.add(record_id)
                content = row.get("content") or {}
                freetext = content.get("freetext") or {}
                described = content.get("descriptiveNonRepeating") or {}
                history, owners = _notes(freetext, SMITHSONIAN_HISTORY), _notes(freetext, SMITHSONIAN_OWNERS)
                counts["smithsonian_record"] += 1
                counts[f"smithsonian_record_{unit}"] += 1
                counts["smithsonian_with_ownership_text"] += 1 if history or owners else 0
                payload = {key: as_text(row.get(key)) for key in ("unitCode", "type", "linkedId", "url", "hash", "docSignature", "timestamp", "lastTimeUpdated", "version")}
                payload |= {"unit": unit, "title": row.get("title"),
                            "record_link": described.get("record_link") or content.get("record_link"),
                            "metadata_usage": as_text(described.get("metadata_usage") or content.get("metadata_usage")),
                            "provenance_verbatim": "\n\n".join(history) or None,
                            "previous_owners_verbatim": json.dumps(owners, ensure_ascii=False) if owners else None,
                            "content": json.dumps(content, ensure_ascii=False),
                            "source_file_url": listed.get(name)}
                yield _record("smithsonian", record_id, "record", row.get("title"), payload, note, f"{SMITHSONIAN}/{unit}/{name}")


def _labels(items: Any) -> list[str]:
    return [str(i.get("_label")) for i in items or [] if isinstance(i, Mapping) and i.get("_label")]


def yale_records(ids_text: str, objects: Iterable[tuple[str, bytes]], note: str, counts: collections.Counter) -> Iterator[Record]:
    """Each fetched object, with its names, identifiers, statements and makers as Yale writes them."""
    listed = {line.strip() for line in ids_text.splitlines() if line.strip()}
    counts["yale_ids_listed"] = len(listed)
    fetched: set[str] = set()
    for key, data in objects:
        counts["yale_files_read"] += 1
        found = json.loads(data)
        url = str(found.get("id") or "")
        if not url:
            counts["yale_files_left_out_no_id"] += 1
            continue
        if url in fetched:
            counts["yale_files_left_out_repeated_id"] += 1
            continue
        fetched.add(url)
        statements = [{"classified_as": _labels(s.get("classified_as")), "content": s.get("content")}
                      for s in found.get("referred_to_by") or [] if isinstance(s, Mapping)]
        history = [str(s["content"]) for s in statements if s["content"] and set(s["classified_as"]) & set(YALE_HISTORY)]
        makers = [{"role": _labels(p.get("classified_as")), "carried_out_by": _labels(p.get("carried_out_by")),
                   "statement": [r.get("content") for r in p.get("referred_to_by") or [] if isinstance(r, Mapping)]}
                  for p in ((found.get("produced_by") or {}).get("part") or [found.get("produced_by") or {}]) if isinstance(p, Mapping) and p]
        pages = [a.get("id") for s in found.get("subject_of") or [] for d in s.get("digitally_carried_by") or [] for a in d.get("access_point") or [] if a.get("id")]
        counts["yale_object"] += 1
        counts["yale_with_ownership_text"] += 1 if history else 0
        payload = {"object_url": url, "label": found.get("_label"), "type": found.get("type"),
                   "names": json.dumps([{"type": n.get("type"), "classified_as": _labels(n.get("classified_as")), "content": n.get("content")}
                                        for n in found.get("identified_by") or [] if isinstance(n, Mapping)], ensure_ascii=False),
                   "statements": json.dumps(statements, ensure_ascii=False),
                   "provenance_verbatim": "\n\n".join(history) or None,
                   "makers": json.dumps(makers, ensure_ascii=False),
                   "classified_as": json.dumps(_labels(found.get("classified_as")), ensure_ascii=False),
                   "member_of": json.dumps(_labels(found.get("member_of")), ensure_ascii=False),
                   "current_owner": json.dumps(_labels(found.get("current_owner")), ensure_ascii=False),
                   "made_of": json.dumps(_labels(found.get("made_of")), ensure_ascii=False),
                   "equivalent": json.dumps([e.get("id") for e in found.get("equivalent") or [] if e.get("id")]),
                   "pages": json.dumps(pages)}
        yield _record("yale", url.rsplit("/", 1)[-1], "record", found.get("_label"), payload, note, key)
    counts["yale_ids_listed_not_fetched"] = len(listed - fetched)
    counts["yale_objects_fetched_not_listed"] = len(fetched - listed)
