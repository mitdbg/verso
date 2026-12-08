"""Museum open data: its own source, every row and file counted, fields kept as written, read in pages,
and nothing existing changed: the records source and its snapshot are byte for byte the same.

The rows are small and shaped like the real files: the real files' headers and field names, with
values cut down. The counts on the whole files are in the PACT's evidence/museum-proof.txt."""
import collections
import csv
import dataclasses
import gzip
import io
import json
import tarfile
from pathlib import Path

import pytest
import yaml

from tests import _paths
from tests.test_records import world
import tests.test_export_records as E

from okg.substrate.concord.packs import extract, parse_pack  # noqa: E402
from okg.substrate.library.sources.document_versions import DocumentVersionFacts  # noqa: E402
from provenance_sources import loss_match, museum_open_data as M, museum_source as S, owner_index, ownership, records as rec  # noqa: E402
import export_findings as F  # noqa: E402
import export_records as X  # noqa: E402

#: The real files' headers.
HEADERS = {
    "moma": "Title,Artist,ConstituentID,ArtistBio,Nationality,BeginDate,EndDate,Gender,Date,Medium,Dimensions,CreditLine,AccessionNumber,Classification,Department,DateAcquired,Cataloged,ObjectID,URL,ImageURL,OnView,Circumference (cm),Depth (cm),Diameter (cm),Height (cm),Length (cm),Weight (kg),Width (cm),Seat Height (cm),Duration (sec.)".split(","),
    "nga_objects": "objectid,uuid,accessioned,accessionnum,locationid,title,displaydate,beginyear,endyear,visualbrowsertimespan,medium,dimensions,inscription,markings,attributioninverted,attribution,provenancetext,creditline,classification,subclassification,visualbrowserclassification,parentid,isvirtual,departmentabbr,portfolio,series,volume,watermarks,lastdetectedmodification,wikidataid,customprinturl".split(","),
    "nga_links": "objectid,constituentid,displayorder,roletype,role,prefix,suffix,displaydate,beginyear,endyear,country,zipcode".split(","),
    "nga_people": "constituentid,uuid,ulanid,preferreddisplayname,forwarddisplayname,lastname,displaydate,artistofngaobject,beginyear,endyear,visualbrowsertimespan,nationality,visualbrowsernationality,constituenttype,wikidataid".split(","),
    "tate_works": "id,accession_number,artist,artistRole,artistId,title,dateText,medium,creditLine,year,acquisitionYear,dimensions,width,height,depth,units,inscription,thumbnailCopyright,thumbnailUrl,url".split(","),
    "tate_artists": "id,name,gender,dates,yearOfBirth,yearOfDeath,placeOfBirth,placeOfDeath,url".split(","),
}
NOTES = {"github": "CC0 per GitHub licence field (RAW).", "smithsonian": "si.edu/openaccess refused the fetch (403), so the CC0 wording was not read here.",
         "yale": "Terms pages render only by script, so not read."}
MIA_HISTORY = "[Art dealer, London; sold to Brooks]; Ella S. Martin, Minneapolis (1910; given to Mia)."
NGA_HISTORY = "By 1808 in the collection of Alexis-François Artaud de Montor [1772-1849], Paris; (Duveen Brothers, Inc.)"


def mia(object_id, **more):
    return {"accession_number": "10.1", "artist": "Frederick G. Smith", "classification": "Drawings", "creditline": "Gift of Mrs. C. J. Martin",
            "dated": "c. 1888–89", "dimension": "68-5/8 x 25-1/8 in.", "id": object_id, "medium": "Pen and ink", "provenance": None,
            "rights_type": "Public Domain", "see_also": ["0", "1"], "title": f"Design {object_id}", "image_height": 9807, **more}


def tar_of(members):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, body in members:
            info = tarfile.TarInfo(name)
            if body is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(body)
                tar.addfile(info, io.BytesIO(body))
    return out.getvalue()


MIA = [("collection-main/readme.md", b"CC0"), ("collection-main/objects/", None), ("collection-main/objects/0/", None),
       ("collection-main/objects/0/1.json", json.dumps(mia(1, provenance=MIA_HISTORY)).encode()),
       ("collection-main/objects/124/1.json", json.dumps(mia("http://api.artsmia.org/objects/1", role="Artist")).encode()),
       ("collection-main/objects/124/103304.json", json.dumps(mia(103304)).encode()),
       ("collection-main/objects/0/.json", b""), ("collection-main/objects/0/250.json", b"136\n"), ("collection-main/objects/0/7.json", b"  \n")]


def table(head, rows):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(head)
    for row in rows:
        writer.writerow([row.get(h, "") for h in head])
    return out.getvalue()


MOMA = [{"Title": "Ferdinandsbrücke Project", "Artist": "Otto Wagner", "ObjectID": "2", "CreditLine": "Fractional and promised gift", "URL": "https://www.moma.org/collection/works/2", "Height (cm)": "48.6"},
        {"Title": "", "Artist": "Christian de Portzamparc", "ObjectID": "3"}, {"Title": "Again", "ObjectID": "2"}, {"Title": "No id"}]
NGA = [{"objectid": "0", "accessionnum": "1937.1.2.c", "title": "Saint James Major", "dimensions": "painted surface: 62.2 × 34.8 cm\noverall: 66.7 cm", "provenancetext": NGA_HISTORY, "attribution": "Grifo di Tancredi"},
       {"objectid": "1", "title": "Madonna"}]
NGA_LINKS = [{"objectid": "0", "constituentid": "12", "displayorder": "4", "roletype": "owner", "role": "current owner", "displaydate": "1937 -"},
             {"objectid": "0", "constituentid": "427", "displayorder": "3", "roletype": "owner", "role": "previous owner", "beginyear": "1936", "endyear": "1937"},
             {"objectid": "0", "constituentid": "999", "roletype": "owner"}, {"objectid": "77", "constituentid": "12"}]
NGA_PEOPLE = [{"constituentid": "12", "preferreddisplayname": "National Gallery of Art", "constituenttype": "corporate", "wikidataid": "Q214867"},
              {"constituentid": "427", "preferreddisplayname": "The A.W. Mellon Educational and Charitable Trust"}, {"constituentid": "9", "preferreddisplayname": "Anonymous"}]
TATE = [{"id": "1035", "accession_number": "A00001", "artist": "Blake, Robert", "artistId": "38", "title": "A Figure Bowing", "creditLine": "Presented by Mrs John Richmond 1922", "url": "http://www.tate.org.uk/art/artworks/a00001"},
        {"id": "1036", "artist": "Unknown", "artistId": "5", "title": "Two Drawings"}]
TATE_ARTISTS = [{"id": "38", "name": "Blake, Robert", "dates": "1767–1827", "url": "http://www.tate.org.uk/art/artists/robert-blake-38"}, {"id": "0", "name": "Abbey, Edwin Austin"}]
URL = "https://smithsonian-open-access.s3-us-west-2.amazonaws.com/metadata/edan/saam/"


def edan(record_id, title, notes=(), **more):
    return {"id": record_id, "version": "", "unitCode": "SAAM", "type": "edanmdm", "url": f"edanmdm:{record_id}", "title": title, "hash": "h",
            "content": {"descriptiveNonRepeating": {"record_ID": record_id, "record_link": f"http://n2t.net/{record_id}", "metadata_usage": {"access": "CC0"}},
                        "freetext": {"notes": [{"label": label, "content": text} for label, text in notes], "creditLine": [{"label": "Credit Line", "content": "Gift"}]}}, **more}


SMITHSONIAN = [edan("saam_1", "Portrait", [("Provenance", "John Doe, New York, 1920"), ("Provenance", "sold to Jane Roe, 1931"), ("Exhibition History", "1950")]),
               edan("saam_2", "Landscape", [("Previous custodian or owner", "Rich Collector")]), edan("saam_1", "Portrait again")]


def yale(uuid, label, provenance=None):
    statements = [{"type": "LinguisticObject", "content": "Gift of a donor", "classified_as": [{"_label": "Credit Line"}]}]
    if provenance:
        statements.append({"type": "LinguisticObject", "content": provenance, "classified_as": [{"_label": "Provenance"}]})
    return {"id": f"https://lux.collections.yale.edu/data/object/{uuid}", "type": "HumanMadeObject", "_label": label, "referred_to_by": statements,
            "identified_by": [{"type": "Identifier", "content": "1961.18.1", "classified_as": [{"_label": "Accession Number"}]}],
            "produced_by": {"part": [{"type": "Production", "classified_as": [{"_label": "Artist"}], "carried_out_by": [{"_label": "Artist: Unknown, Spanish"}]}]},
            "member_of": [{"_label": "European Art Collection, Yale University Art Gallery"}], "equivalent": [{"id": "http://www.wikidata.org/entity/Q49325542"}],
            "subject_of": [{"digitally_carried_by": [{"access_point": [{"id": "https://artgallery.yale.edu/collections/objects/63807"}]}]}]}


def empty(root: Path) -> None:
    """The museum files with no records: an empty tarball, tables with their headers, the notes."""
    tables = {M.MOMA_TABLE: "moma", M.NGA_OBJECTS: "nga_objects", M.NGA_LINKS: "nga_links", M.NGA_PEOPLE: "nga_people", M.TATE_WORKS: "tate_works", M.TATE_ARTISTS: "tate_artists"}
    for key, name in tables.items():
        (root / key).parent.mkdir(parents=True, exist_ok=True)
        (root / key).write_text(",".join(HEADERS[name]) + "\n", encoding="utf-8")
    (root / M.MIA_TAR).parent.mkdir(parents=True, exist_ok=True)
    (root / M.MIA_TAR).write_bytes(tar_of([]))
    for unit in M.UNITS:
        (root / M.SMITHSONIAN / unit).mkdir(parents=True, exist_ok=True)
        (root / M.SMITHSONIAN / unit / "index.txt").write_text("", encoding="utf-8")
    (root / M.YALE_OBJECTS).mkdir(parents=True, exist_ok=True)
    (root / M.YALE_IDS).write_text("", encoding="utf-8")
    for which, key in M.NOTES.items():
        (root / key).write_text(f"# note\nURL: x\nLicence wording: {NOTES[which]}\n", encoding="utf-8")


def fill(root: Path) -> None:
    empty(root)
    (root / M.MIA_TAR).write_bytes(tar_of(MIA))
    for key, name, rows in ((M.MOMA_TABLE, "moma", MOMA), (M.NGA_OBJECTS, "nga_objects", NGA), (M.NGA_LINKS, "nga_links", NGA_LINKS),
                            (M.NGA_PEOPLE, "nga_people", NGA_PEOPLE), (M.TATE_WORKS, "tate_works", TATE), (M.TATE_ARTISTS, "tate_artists", TATE_ARTISTS)):
        (root / key).write_text(table(HEADERS[name], rows), encoding="utf-8")
    saam = root / M.SMITHSONIAN / "saam"
    (saam / "index.txt").write_text(f"{URL}00.txt\n{URL}01.txt\n", encoding="utf-8")
    (saam / "00.txt").write_text("".join(json.dumps(r) + "\n" for r in SMITHSONIAN) + "\n", encoding="utf-8")
    (saam / "ff.txt").write_text("", encoding="utf-8")
    (root / M.YALE_IDS).write_text("".join(f"https://lux.collections.yale.edu/data/object/{u}\n" for u in ("a1", "b2", "c3")), encoding="utf-8")
    (root / M.YALE_OBJECTS / "f58c.json.gz").write_bytes(gzip.compress(json.dumps(yale("a1", "The Entombment", "Ex coll. A, Madrid; sold 1932")).encode()))
    (root / M.YALE_OBJECTS / "0d1e.json.gz").write_bytes(gzip.compress(json.dumps(yale("d4", "Poster")).encode()))


@dataclasses.dataclass
class Read:
    versions: list
    counts: collections.Counter
    hashes: dict


def read(root: Path) -> Read:
    files = S.MuseumFiles(root)
    counts = collections.Counter()
    versions = list(S.museum_versions(files, counts))
    return Read(versions, counts, files.hashes)


def filled(tmp_path) -> Path:
    root = tmp_path / "data"
    fill(root)
    return root


def payload(reading, entity, family="record"):
    return next(v.values[0].payload for v in reading.versions if v.entity == entity and v.family == family)


def test_every_row_and_file_is_counted_as_used_or_left_out_by_name(tmp_path):
    reading = read(filled(tmp_path))
    c = reading.counts
    assert (c["mia_object_files_read"], c["mia_object"], c["mia_files_left_out_empty"], c["mia_files_left_out_a_number_only"], c["mia_files_left_out_not_named_by_an_id"]) == (6, 3, 1, 1, 1)
    assert (c["mia_tar_members_not_object_files"], c["mia_object_in_own_folder"], c["mia_object_in_other_folder"], c["mia_objects_distinct"], c["mia_objects_with_no_copy_in_own_folder"]) == (3, 1, 2, 2, 1)
    assert (c["moma_rows_read"], c["moma_artwork"], c["moma_rows_left_out_repeated_object_id"], c["moma_rows_left_out_no_object_id"]) == (4, 2, 1, 1)
    assert (c["nga_object_rows_read"], c["nga_object"], c["nga_with_ownership_text"]) == (2, 2, 1)
    assert (c["nga_object_constituent_rows_read"], c["nga_object_constituent_rows_used"], c["nga_object_constituent_rows_left_out_constituent_not_in_table"],
            c["nga_object_constituent_rows_left_out_object_not_in_table"]) == (4, 2, 1, 1)
    assert (c["nga_constituent_rows_read"], c["nga_constituent_rows_used"], c["nga_constituent_rows_named_by_no_object"]) == (3, 2, 1)
    assert (c["tate_rows_read"], c["tate_artwork"], c["tate_artworks_artist_not_in_artist_table"], c["tate_artist_rows_used"], c["tate_artist_rows_named_by_no_artwork"]) == (2, 2, 1, 1, 1)
    assert (c["smithsonian_index_lines"], c["smithsonian_files_read"], c["smithsonian_listed_files_not_held"], c["smithsonian_files_held_not_listed"]) == (2, 2, 1, 1)
    assert (c["smithsonian_rows_read"], c["smithsonian_record"], c["smithsonian_rows_left_out_repeated_id"], c["smithsonian_blank_lines"], c["smithsonian_with_ownership_text"]) == (3, 2, 1, 1, 2)
    assert (c["yale_ids_listed"], c["yale_files_read"], c["yale_object"], c["yale_ids_listed_not_fetched"], c["yale_objects_fetched_not_listed"], c["yale_with_ownership_text"]) == (3, 2, 2, 2, 1, 1)
    kinds = collections.Counter(v.doc_kind for v in reading.versions)
    assert kinds == {"mia_object": 3, "moma_artwork": 2, "nga_object": 2, "tate_artwork": 2, "smithsonian_record": 2, "yale_object": 2}
    assert sum(kinds.values()) == sum(c[k] for k in M.KINDS.values())


def test_ids_are_stable_unique_and_prefixed_by_source_and_every_file_is_hashed(tmp_path):
    root = filled(tmp_path)
    reading = read(root)
    versions = reading.versions
    assert len({(v.entity, v.version) for v in versions}) == len(versions)
    assert {v.entity for v in versions} == {"mia:1", "mia:103304", "moma:2", "moma:3", "nga:0", "nga:1", "tate:1035", "tate:1036", "smithsonian:saam_1", "smithsonian:saam_2", "yale:a1", "yale:d4"}
    assert {v.family for v in versions if v.entity == "mia:1"} == {"file:objects/0/1.json", "file:objects/124/1.json"}
    again = read(root)
    assert [(v.entity, v.version, v.values[0].payload) for v in again.versions] == [(v.entity, v.version, v.values[0].payload) for v in versions]
    assert set(reading.hashes) == {k for k, _ in M.files(root)}
    assert f"{M.SMITHSONIAN}/saam/00.txt" in reading.hashes and f"{M.YALE_OBJECTS}/f58c.json.gz" in reading.hashes
    facts = DocumentVersionFacts("provenance")
    for v in versions:
        facts.add(v)


def test_fields_stay_as_written_with_the_terms_note_and_the_ownership_text(tmp_path):
    reading = read(filled(tmp_path))
    own, other = payload(reading, "mia:1", "file:objects/0/1.json"), payload(reading, "mia:1", "file:objects/124/1.json")
    assert own["provenance"] == own["provenance_verbatim"] == MIA_HISTORY and own["copy_place"] == "own_folder" and other["copy_place"] == "other_folder"
    assert other["id"] == "http://api.artsmia.org/objects/1" and other["role"] == "Artist" and "provenance_verbatim" not in other
    assert own["see_also"] == '["0", "1"]' and own["image_height"] == 9807 and own["dated"] == "c. 1888–89"
    assert own["terms_note"] == NOTES["github"] and own["source_file"] == f"{M.MIA_TAR}:objects/0/1.json"
    moma = payload(reading, "moma:2")
    assert moma["URL"] == "https://www.moma.org/collection/works/2" and moma["Height (cm)"] == "48.6" and moma["Title"] == "Ferdinandsbrücke Project" and "Date" not in moma
    assert next(v.title for v in reading.versions if v.entity == "moma:3") == "3"
    nga = payload(reading, "nga:0")
    assert nga["provenancetext"] == nga["provenance_verbatim"] == NGA_HISTORY and nga["dimensions"].count("\n") == 1
    people = json.loads(nga["constituents"])
    assert [(p["role"], p["constituent"]["preferreddisplayname"]) for p in people] == [("current owner", "National Gallery of Art"), ("previous owner", "The A.W. Mellon Educational and Charitable Trust")]
    tate = payload(reading, "tate:1035")
    assert json.loads(tate["artist_record"])["dates"] == "1767–1827" and tate["creditLine"] == "Presented by Mrs John Richmond 1922" and "artist_record" not in payload(reading, "tate:1036")
    saam = payload(reading, "smithsonian:saam_1")
    assert saam["provenance_verbatim"] == "John Doe, New York, 1920\n\nsold to Jane Roe, 1931" and saam["source_file_url"] == URL + "00.txt"
    assert json.loads(saam["content"]) == SMITHSONIAN[0]["content"] and saam["metadata_usage"] == '{"access": "CC0"}' and saam["terms_note"] == NOTES["smithsonian"]
    assert json.loads(payload(reading, "smithsonian:saam_2")["previous_owners_verbatim"]) == ["Rich Collector"]
    lux = payload(reading, "yale:a1")
    assert lux["provenance_verbatim"] == "Ex coll. A, Madrid; sold 1932" and lux["object_url"].endswith("/a1") and json.loads(lux["pages"]) == ["https://artgallery.yale.edu/collections/objects/63807"]
    assert json.loads(lux["makers"])[0]["carried_out_by"] == ["Artist: Unknown, Spanish"] and json.loads(lux["equivalent"]) == ["http://www.wikidata.org/entity/Q49325542"]
    assert lux["terms_note"] == NOTES["yale"]


def test_the_records_snapshot_is_byte_identical_with_and_without_the_museum_files(tmp_path):
    root, labels, units = world(tmp_path)
    before = rec.read_all(root, labels, units)
    rec.save_snapshot(before, tmp_path / "before.json.gz")
    fill(root)
    after = rec.read_all(root, labels, units)
    rec.save_snapshot(after, tmp_path / "after.json.gz")
    assert (tmp_path / "before.json.gz").read_bytes() == (tmp_path / "after.json.gz").read_bytes()
    assert after.hashes == before.hashes and not set(after.hashes) & {k for k, _ in M.files(root)}
    assert not [v for v in after.versions if v.doc_kind in M.KINDS.values()]


def test_no_check_and_no_export_reads_the_new_records(tmp_path):
    new = read(filled(tmp_path)).versions
    assert not list(ownership.version_records(new)) and not [r for v in new for r in owner_index.party_rows(v)] and not list(loss_match.subjects_of(new))
    pack = parse_pack(yaml.safe_load((_paths.ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8")))
    assert not extract(pack, new, {}).items
    assert not {value.name for v in new for value in v.values} & {"museum_painting", "ownership_event", "french_notice", "stated_number", "property_card", "ledger_entry", "read_counts"}
    docs = [dataclasses.asdict(v) for v in new]
    images = F.Images(tmp_path, None)
    plain, _, _ = X.build(E.ROWS, E.versions(), E.CARDS, E.PAGES, images, E.FINDINGS)
    mixed, _, _ = X.build(E.ROWS, E.versions() + docs, E.CARDS, E.PAGES, images, E.FINDINGS)
    assert mixed.records == plain.records


def facts_of(root, page_size):
    adapter = S.ProvenanceMuseums(deployment="provenance", data_root=root, page_size=page_size)
    run = adapter.run("r", mode="scope_complete")
    facts = sorted(json.dumps(dataclasses.asdict(f), sort_keys=True, default=str) for f in run.facts)
    return adapter, run, facts


def test_the_source_writes_page_by_page_and_pages_change_no_fact(tmp_path):
    root = filled(tmp_path)
    small, run, paged = facts_of(root, 2)
    whole, _, one = facts_of(root, 10**6)
    assert paged == one and small.paging["pages"] == 7 and small.paging["largest_page"] == 2 and whole.paging["pages"] == 1
    assert run.completed_scope is True and run.next_cursor == {} and run.applied_token_authority == "exact"
    assert run.applied_raw_token == small.change_probe.build_token()
    assert any(S.SUMMARY_ENTITY in f for f in paged) and small.counts == whole.counts and small.counts["mia_object"] == 3


def test_a_file_that_changes_during_the_run_stops_it(tmp_path):
    root = filled(tmp_path)
    adapter = S.ProvenanceMuseums(deployment="provenance", data_root=root)
    run = adapter.run("r", mode="scope_complete")
    (root / M.TATE_WORKS).write_text(table(HEADERS["tate_works"], TATE[:1]), encoding="utf-8")
    with pytest.raises(M.MuseumDataError, match="changed while the run read it"):
        list(run.facts)


def test_the_registry_names_the_museums_source():
    registry = yaml.safe_load((_paths.ROOT / "source_registry.yaml").read_text(encoding="utf-8"))["sources"]
    entry = registry["museums"]
    assert entry["ownership_id"] == "provenance.museums" and entry["module"] == "provenance_sources.museum_source" and entry["class"] == "ProvenanceMuseums"
    assert entry["deletion_semantics"] == "missing_from_completed_scope" and "predecessor_source" not in entry
    assert registry["records"]["module"] == "provenance_sources.adapters" and "museum" not in json.dumps(registry["records"])


def test_a_row_wider_than_its_header_stops_the_read():
    head, rows = M.table([b"a,b\n1,2\n3,4,5\n"], "t.csv")
    with pytest.raises(M.MuseumDataError, match="3 cells under 2 columns"):
        list(rows)


def test_a_table_read_in_pieces_keeps_cells_that_run_over_lines():
    body = '﻿id,text\n1,"one\ntwo, ü"\n2,x\n'.encode("utf-8")
    head, rows = M.table([body[i:i + 3] for i in range(0, len(body), 3)], "t.csv")
    assert head == ["id", "text"] and list(rows) == [["1", "one\ntwo, ü"], ["2", "x"]]


def test_a_note_with_no_licence_line_stops_the_read():
    with pytest.raises(M.MuseumDataError, match="Licence wording"):
        M.terms_note("# x\nURL: y\n", "NOTE.md")
