"""The provenance workbench: a small real records file served by Atlas, and the shortlist."""
import json
import sqlite3

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from services.verso import findings as PF
from services.verso import workbench as W
from services.verso.app import create_app
from services.verso.edge import EdgeSettings

BUNDLE = {"format": 1, "generation": "g", "exported_at": "x", "lead": "l", "hand_read": "h", "machine_reading": "m", "photo_link_label": "p", "records": [], "checks": [],
          "findings": [], "artifacts": [], "photo_links": []}
LABEL = "agrees with one blind model reader, no person checked"
SOURCE = {"name": "National Archives", "ref": "Card", "url": "https://catalog.archives.gov/id/1"}


def body(rid, kind, title, compare=None, numbers=(), size=(), chain=None, checks=()):
    return {"id": rid, "kind": kind, "kind_label": kind, "title": title, "artist": None, "source": SOURCE, "fields": [{"label": "Title", "value": title}], "numbers": list(numbers),
            "compare": compare or {}, "images": [], "reading": [], "chain": chain, "checks": list(checks), "size": list(size), "image_note": None, "unit": title}


def num(kind, verbatim, how="stated", norm=None, sentence=None):
    return {"kind": kind, "norm": norm or verbatim, "verbatim": verbatim, "how": how, **({"sentence": sentence} if sentence else {})}


CHAIN = {"kind": "steps", "label": "x", "entries": [{"step": {"year": 1941, "text": "sold"}}, {"gap": {"from": 1941, "to": 1950, "years": 9, "undated_between": 0}}, {"step": {"year": 1950, "text": "given"}}, {"step": {"year": None, "text": "later"}}]}
RECORDS = [
    (body("notice:MNR00234", "notice", "Portrait du prince", {"title": ["Portrait du prince"], "munich": ["1758"], "linz": ["2225"], "size": ["H. 1,31 ; La. 1,04 m."], "marks": ["769"], "artist": ["KRUGER Franz"]},
          [num("mnr", "MNR 234", norm="234"), num("munich", "1758", "extracted", sentence="1758 : numéro"), num("linz", "2225"), num("wikidata", "Q1", norm="q1")], [[131.0, 104.0]], CHAIN), "Dietrich Louvre", "1758 MNR 234"),
    (body("card:11", "card", "Portrait of Prince Adalbert", {"title": ["Portrait of Prince Adalbert"], "munich": ["769 Aussee 678"], "linz": ["2225/996 (machine reading)"], "artist": ["Krüger"]},
          [num("munich", "769 Aussee 678", norm="769"), num("linz", "2225/996", "machine", norm="2225"), num("naid", "11")], [[104.5, 132.0]]), "Krüger Hitler", "769 Aussee 678 2225/996 11"),
    (body("card:20", "card", "Landscape with Castle", {"title": ["Landscape with Castle"], "munich": ["1758 Aussee 1557"], "artist": ["Krüger"]}, [num("munich", "1758 Aussee 1557", norm="1758"), num("naid", "20")], [[191.0, 130.0]]), "", "1758 Aussee 1557 20"),
    (body("wikidata:Q1", "wikidata", "Portrait d'amiral", {"title": ["Portrait d’amiral"], "munich": ["769"], "mnr": ["MNR00234"]}, [num("wikidata", "Q1", norm="q1"), num("munich", "769"), num("mnr", "MNR00234", norm="234")]), "Winterhalter", "Q1 769 MNR00234"),
    (body("photo:Q1-769", "photo", "Munich photo for number 769", {"munich": ["769"]}, [num("munich", "769", "link"), num("wikidata", "Q1", "link", norm="q1")]), "", "769"),
]


def make(tmp_path, schema="1"):
    (tmp_path / "images").mkdir(exist_ok=True)
    (tmp_path / "findings.json").write_text(json.dumps(BUNDLE), encoding="utf-8")
    db = sqlite3.connect(tmp_path / "records.sqlite")
    db.executescript("""create table meta(key text primary key, value text);
        create table records(id text primary key, kind text, title text, artist text, source text, thumb text, body text);
        create table numbers(kind text, norm text, verbatim text, how text, record_id text, sentence text);
        create table confirmed(a text, b text, kind text, label text);
        create table finding_records(finding text, record_id text, position integer);
        create virtual table search using fts5(record_id unindexed, title, people, numbers, text, tokenize="unicode61 remove_diacritics 2");""")
    meta = {"schema": schema, "generation": "okg:gen:2026:abc", "exported_at": "x", "lead": "A lead", "machine_reading": "It has errors.", "photo_link_label": LABEL,
            "counts": json.dumps({"kinds": [{"kind": "card", "label": "National Archives card", "count": 2}]})}
    db.executemany("insert into meta values(?,?)", meta.items())
    for record, people, numbers in RECORDS:
        db.execute("insert into records values(?,?,?,?,?,?,?)", (record["id"], record["kind"], record["title"], None, json.dumps(SOURCE), None, json.dumps(record)))
        db.executemany("insert into numbers values(?,?,?,?,?,?)", [(n["kind"], n["norm"], n["verbatim"], n["how"], record["id"], n.get("sentence")) for n in record["numbers"]])
        db.execute("insert into search values(?,?,?,?,?)", (record["id"], record["title"], people, numbers, ""))
    db.execute("insert into confirmed values(?,?,?,?)", ("photo:Q1-769", "wikidata:Q1", "photo", LABEL))
    db.executemany("insert into finding_records values(?,?,?)", [("number-MNR00234", "notice:MNR00234", 0), ("number-MNR00234", "card:20", 1)])
    db.commit()
    db.close()
    return PF.Settings(tmp_path)


@pytest.fixture()
def c(tmp_path, monkeypatch):
    notes = tmp_path / "notes"
    notes.mkdir()
    monkeypatch.setenv("ATLAS_PROVENANCE_NOTES_DIR", str(notes))
    with TestClient(create_app(edge=EdgeSettings(), findings=make(tmp_path), provenance_chat=APIRouter())) as client:
        yield client


ORIGIN = {"origin": "http://testserver", "host": "testserver"}


@pytest.mark.parametrize("q, kind, value", [("Munich 1758", "munich", "1758"), ("MNR 234", "mnr", "234"), ("MNR00234", "mnr", "234"), ("Q66317305", "wikidata", "q66317305"),
                                             ("q 1", "wikidata", "q1"), ("Linz 2225/996", "linz", "2225/996"), ("1943.246", None, "1943.246"), ("mun. 769", "munich", "769"), ("Dietrich", None, None),
                                             # The forms a number is written in on a stretcher, a label or a list.
                                             ("Mü 4544", "munich", "4544"), ("Mü-Nr. 4544", "munich", "4544"), ("Mü. 8757", "munich", "8757"), ("Linz-Nr. 1607", "linz", "1607"), ("Munich no. 1758", "munich", "1758"),
                                             ("K-25826", None, "k-25826"), ("Etienne Nicolas", None, None)])
def test_a_query_names_a_kind_of_number(q, kind, value):
    assert W.parse_query(q) == {"kind": kind, "value": value}


def test_a_munich_number_answers_exactly_and_says_how_each_was_read(c):
    found = c.get("/api/atlas/provenance/search", params={"q": "Munich 1758"}).json()
    assert found["reads_as"] == "Munich number"
    assert [r["id"] for r in found["numbers"]] == ["card:20", "notice:MNR00234"]
    assert found["numbers"][1]["match"]["how"] == "extracted"
    assert found["numbers"][1]["match"]["sentence"] == "1758 : numéro"


def test_a_bare_number_finds_any_kind_and_a_confirmed_link_is_not_a_number_match(c):
    ids = [r["id"] for r in c.get("/api/atlas/provenance/search", params={"q": "769"}).json()["numbers"]]
    assert "card:11" in ids and "wikidata:Q1" in ids and "photo:Q1-769" not in ids


def test_a_machine_read_linz_number_is_found_and_marked(c):
    found = c.get("/api/atlas/provenance/search", params={"q": "Linz 2225"}).json()["numbers"]
    assert {r["id"]: r["match"]["how"] for r in found} == {"notice:MNR00234": "stated", "card:11": "machine"}


def test_names_match_without_accents_and_show_where(c):
    found = c.get("/api/atlas/provenance/search", params={"q": "kruger"}).json()
    assert [r["id"] for r in found["text"]] == ["card:11"]
    assert found["text"][0]["match"]["where"] == "Name" and "\x02" in found["text"][0]["match"]["snippet"]
    assert found["kinds"] == {"card": 1}
    assert c.get("/api/atlas/provenance/search", params={"q": "Dietrich", "kind": "card"}).json()["text"] == []


def test_a_number_never_matches_as_the_start_of_a_longer_one():
    assert W.match_expression("Linz 2225") == '"Linz" "2225"'
    assert W.match_expression("Winterh") == '"Winterh"*'


def test_a_search_of_only_punctuation_finds_nothing_and_does_not_fail(c):
    found = c.get("/api/atlas/provenance/search", params={"q": '"*('}).json()
    assert found["numbers"] == [] and found["text"] == []


def test_a_record_has_its_links_with_machine_reading_kept_apart(c):
    record = c.get("/api/atlas/provenance/records/notice:MNR00234").json()
    groups = {g["key"]: g for g in record["links"]}
    assert [i["id"] for i in groups["munich:1758:s"]["items"]] == ["card:20"]
    assert [i["id"] for i in groups["wikidata:q1:s"]["items"]] == ["wikidata:Q1"]
    assert [i["id"] for i in groups["mnr:234:s"]["items"]] == ["wikidata:Q1"]
    assert groups["linz:2225:m"]["machine"] is True and [i["id"] for i in groups["linz:2225:m"]["items"]] == ["card:11"]
    assert "linz:2225:s" not in groups
    assert record["findings"] == ["number-MNR00234"]


def test_a_confirmed_photo_link_carries_its_label(c):
    groups = {g["key"]: g for g in c.get("/api/atlas/provenance/records/wikidata:Q1").json()["links"]}
    assert groups["confirmed:photo"]["label"] == LABEL
    assert groups["confirmed:photo"]["items"][0]["match"]["how_words"] == LABEL
    # A photo's own number travels only as the confirmed link.
    assert all(i["id"] != "photo:Q1-769" for g in groups.values() if g["key"] != "confirmed:photo" for i in g["items"])


def test_no_record_is_a_404_and_no_file_is_a_stated_404(c, tmp_path):
    assert c.get("/api/atlas/provenance/records/card:999").status_code == 404
    with TestClient(create_app(edge=EdgeSettings(), findings=PF.Settings(tmp_path / "none"), provenance_chat=APIRouter())) as bare:
        answer = bare.get("/api/atlas/provenance/search", params={"q": "x"})
    assert answer.status_code == 404 and "not loaded" in answer.json()["detail"]


def test_a_file_of_another_schema_is_a_stated_error(tmp_path):
    with TestClient(create_app(edge=EdgeSettings(), findings=make(tmp_path, schema="0"), provenance_chat=APIRouter())) as client:
        answer = client.get("/api/atlas/provenance/search", params={"q": "x"})
    assert answer.status_code == 500 and "schema" in answer.json()["detail"]


def test_compare_lines_fields_up_and_marks_differences_as_written(c):
    data = c.get("/api/atlas/provenance/compare", params={"ids": "notice:MNR00234,card:11"}).json()
    rows = {r["key"]: r for r in data["rows"]}
    assert rows["title"]["state"] == "differs" and rows["title"]["state_words"] == "Differs as written"
    assert rows["munich"]["cells"] == [["1758"], ["769 Aussee 678"]] and rows["munich"]["state"] == "differs"
    assert rows["linz"]["state"] == "overlap"    # 2225 and 2225/996 are one number, one with a sub-number
    assert rows["marks"]["state"] == "one"
    assert rows["artist"]["state"] == "differs"


def test_size_is_close_only_by_the_stated_rule(c):
    rows = {r["key"]: r for r in c.get("/api/atlas/provenance/compare", params={"ids": "notice:MNR00234,card:20"}).json()["rows"]}
    assert rows["size"]["state"] in ("far", "one")
    assert W.sizes_state([[[131, 104]], [[104.5, 132]]]) == "close"
    assert W.sizes_state([[[131, 104]], [[191, 130]]]) == "far"
    assert W.sizes_state([[[131, 104]], []]) is None
    assert W.sizes_state([[[100, 100]], [[101.5, 100]], [[103, 100]]]) == "far"    # each pair is held to the rule


def test_case_and_accents_do_not_make_a_difference():
    assert W.row_state("title", [["Portrait d'amiral"], ["PORTRAIT D’AMIRAL"]]) == "same"
    assert W.row_state("title", [["a", "b"], ["b", "c"]]) == "overlap"
    assert W.row_state("munich", [["769"], ["769 Aussee 678"]]) == "same"
    assert W.row_state("title", [["a"], []]) == "one"
    assert W.row_state("inventory", [["35.279"], ["35.299"]]) == "differs"
    assert W.row_state("munich", [["1758/1"], ["1758/2"]]) == "overlap"
    assert W.row_state("munich", [["1758"], ["1758/Aussee 1557"]]) == "same"
    assert W.row_state("munich", [["769"], ["1758"]]) == "differs"
    assert W.row_state("wikidata", [["Q1"], ["Q1 (from the confirmed link)"]]) == "same"
    assert W.row_state("marks", [["Au revers"], ["au revers"]]) == "same"


def test_with_three_records_cells_that_match_share_a_letter():
    cells = [["1758"], ["769"], ["769 Aussee 678"], ["1758/Aussee 1557"], ["1758"]]
    assert W.cell_groups("munich", cells, [[]] * 5, "differs") == ["A", "B", "B", "A", "A"]
    assert W.cell_groups("munich", [["1"], ["2"], ["3"]], [[]] * 3, "differs") == [None, None, None]
    assert W.cell_groups("munich", [["1"], ["1"]], [[]] * 2, "same") == [None, None]
    sizes = [[[131, 104]], [[132.5, 104]], [[104.5, 132]], [], [[191, 130]]]
    assert W.cell_groups("size", [["a"], ["b"], ["c"], [], ["d"]], sizes, "far") == ["A", "A", "A", None, None]


def test_compare_lines_chains_up_by_year_with_undated_steps_last(c):
    data = c.get("/api/atlas/provenance/compare", params={"ids": "notice:MNR00234,card:11"}).json()
    assert [t["year"] for t in data["timeline"]] == [1941, 1950, None]
    assert data["chains"] == [True, False]
    assert data["timeline"][0]["cells"][1] == []


def test_compare_refuses_too_many_and_unknown_records(c):
    assert c.get("/api/atlas/provenance/compare", params={"ids": ",".join(f"card:{i}" for i in range(7))}).status_code == 422
    answer = c.get("/api/atlas/provenance/compare", params={"ids": "card:11,card:999"})
    assert answer.status_code == 404 and "card:999" in answer.json()["detail"]


def test_a_finding_lists_its_records(c):
    assert c.get("/api/atlas/provenance/finding-records/number-MNR00234").json() == {"ids": ["notice:MNR00234", "card:20"]}


def test_the_shortlist_keeps_records_comparisons_and_notes_in_an_append_only_file(c, tmp_path):
    post = lambda body: c.post("/api/atlas/provenance/shortlist", json=body, headers=ORIGIN)
    assert post({"op": "add", "ids": ["notice:MNR00234"]}).status_code == 200
    assert post({"op": "add", "ids": ["notice:MNR00234", "card:11"], "note": "Two cards"}).json() == {"key": "compare:notice:MNR00234,card:11"}
    assert post({"op": "note", "key": "notice:MNR00234", "note": " Read the back of the frame "}).status_code == 200
    assert post({"op": "remove", "key": "compare:notice:MNR00234,card:11"}).status_code == 200
    listed = c.get("/api/atlas/provenance/shortlist").json()
    assert listed["enabled"] is True
    assert [(i["key"], i["note"], i["records"][0]["title"]) for i in listed["items"]] == [("notice:MNR00234", "Read the back of the frame", "Portrait du prince")]
    lines = (tmp_path / "notes" / "notes.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(l)["op"] for l in lines] == ["add", "add", "note", "remove"]


def test_the_shortlist_survives_a_restart(c, tmp_path):
    c.post("/api/atlas/provenance/shortlist", json={"op": "add", "ids": ["card:11"]}, headers=ORIGIN)
    again = W.NotesStore(tmp_path / "notes")
    assert [i["key"] for i in again.items()] == ["card:11"]


@pytest.mark.parametrize("body, status", [({"op": "add", "ids": ["card:999"]}, 422), ({"op": "add", "ids": []}, 422), ({"op": "note", "key": "card:11", "note": "x"}, 422),
                                          ({"op": "add", "ids": ["card:11"], "note": "x" * (W.MAX_NOTE + 1)}, 422), ({"op": "other"}, 422)])
def test_a_bad_change_is_refused(c, body, status):
    assert c.post("/api/atlas/provenance/shortlist", json=body, headers=ORIGIN).status_code == status


def test_a_change_from_another_site_is_refused(c):
    bad = c.post("/api/atlas/provenance/shortlist", json={"op": "add", "ids": ["card:11"]}, headers={"origin": "https://evil.example", "host": "testserver"})
    assert bad.status_code == 403
    assert c.post("/api/atlas/provenance/shortlist", json={"op": "add", "ids": ["card:11"]}).status_code == 403
    cross = c.post("/api/atlas/provenance/shortlist", json={"op": "add", "ids": ["card:11"]}, headers={**ORIGIN, "sec-fetch-site": "cross-site"})
    assert cross.status_code == 403
    form = c.post("/api/atlas/provenance/shortlist", content=b'{"op":"add"}', headers={**ORIGIN, "content-type": "text/plain"})
    assert form.status_code in (415, 422)


def test_a_named_notes_folder_that_is_missing_is_a_stated_error(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_PROVENANCE_NOTES_DIR", str(tmp_path / "gone"))
    with TestClient(create_app(edge=EdgeSettings(), findings=make(tmp_path), provenance_chat=APIRouter())) as client:
        assert client.get("/api/atlas/provenance/shortlist").status_code == 500
        answer = client.post("/api/atlas/provenance/shortlist", json={"op": "add", "ids": ["card:11"]}, headers=ORIGIN)
    assert answer.status_code == 500 and "does not exist" in answer.json()["detail"] and "gone" not in answer.json()["detail"]


def test_a_write_cut_off_at_the_end_does_not_lose_the_list(tmp_path):
    store = W.NotesStore(tmp_path)
    (tmp_path / "notes.jsonl").write_text('{"op":"add","key":"a","type":"record","ids":["a"],"at":"t"}\n{"op":"no', encoding="utf-8")
    assert [i["key"] for i in store.items()] == ["a"]
    (tmp_path / "notes.jsonl").write_text('{"bad\n{"op":"add","key":"a","type":"record","ids":["a"],"at":"t"}\n', encoding="utf-8")
    with pytest.raises(W.NotesError):
        store.items()


def test_a_note_with_an_unusual_line_separator_keeps_the_list_readable(c):
    post = lambda body: c.post("/api/atlas/provenance/shortlist", json=body, headers=ORIGIN)
    post({"op": "add", "ids": ["card:11"], "note": "one\u2028two\x85three"})
    post({"op": "add", "ids": ["card:20"]})
    items = c.get("/api/atlas/provenance/shortlist").json()["items"]
    assert [i["key"] for i in items] == ["card:11", "card:20"] and "\u2028" in items[0]["note"]


def test_a_save_after_a_cut_off_write_starts_its_own_line(tmp_path):
    store = W.NotesStore(tmp_path)
    (tmp_path / "notes.jsonl").write_bytes(b'{"op":"add","key":"a","type":"record","ids":["a"],"at":"t"}\n{"op":"no\xc3')
    assert [i["key"] for i in store.items()] == ["a"]
    store.write({"op": "note", "key": "a", "note": "kept"})
    store.write({"op": "note", "key": "a", "note": "kept too"})
    assert [i["note"] for i in store.items()] == ["kept too"]


def test_text_results_page_without_repeating_number_matches(c):
    first = c.get("/api/atlas/provenance/search", params={"q": "769"}).json()
    assert {r["id"] for r in first["numbers"]}.isdisjoint(r["id"] for r in first["text"])
    assert first["text_total"] == len(first["text"])


def test_with_no_notes_folder_nothing_pretends_to_save(tmp_path, monkeypatch):
    monkeypatch.delenv("ATLAS_PROVENANCE_NOTES_DIR", raising=False)
    with TestClient(create_app(edge=EdgeSettings(), findings=make(tmp_path), provenance_chat=APIRouter())) as client:
        assert client.get("/api/atlas/provenance/shortlist").json() == {"enabled": False, "items": []}
        answer = client.post("/api/atlas/provenance/shortlist", json={"op": "add", "ids": ["card:11"]}, headers=ORIGIN)
    assert answer.status_code == 503 and "nothing can be saved" in answer.json()["detail"]


def test_compare_sets_a_museums_structured_size_out_in_words(monkeypatch):
    from services.verso import workbench as W
    listed = '[{"notes": "385 x 265 mm", "part": "Netto", "type": "højde", "unit": "centimeter", "value": "38.5"}]'
    bodies = {"a": body("a", "museum", "A", {"size": [listed]}, size=[[38.5]]), "b": body("b", "museum", "B", {"size": ["31 x 23 cm"]}, size=[[31.0, 23.0]])}
    store = W.RecordStore.__new__(W.RecordStore)
    monkeypatch.setattr(store, "body", lambda rid: bodies.get(rid), raising=False)
    monkeypatch.setattr(store, "meta", lambda: {}, raising=False)
    rows = {r["key"]: r for r in store.compare(["a", "b"])["rows"]}
    first = rows["size"]["cells"][0]
    assert first and not any(text.startswith("[{") for text in first) and "38.5" in " ".join(first)
    assert rows["size"]["cells"][1] == ["31 x 23 cm"]


def test_a_search_lists_records_that_name_a_person_before_records_that_mention_the_name(tmp_path):
    import sqlite3
    from services.verso import workbench as W
    path = tmp_path / "records.sqlite"
    db = sqlite3.connect(path)
    db.execute("create table meta(key text primary key, value text)")
    db.execute('create virtual table search using fts5(record_id unindexed, title, people, numbers, text, tokenize="unicode61 remove_diacritics 2")')
    db.executemany("insert into search values(?,?,?,?,?)", [
        ("copy", "Copie d'après Rembrandt; tête d'après Rembrandt", "Ziem Félix", "", ""),
        ("own", "L'Ânesse du prophète Balaam", "Rembrandt", "", ""),
        ("text", "A landscape", "Anonymous", "", "once given to Rembrandt")])
    db.commit()
    db.close()
    scores = W.RecordStore(path).text_scores(W.match_expression("rembrandt"))
    assert sorted(scores, key=scores.get)[0] == "own" and set(scores) == {"copy", "own", "text"}
    assert W.RecordStore(path).text_scores(W.match_expression("prophète balaam")).keys() == {"own"}
