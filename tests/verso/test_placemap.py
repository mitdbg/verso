"""The provenance map: a small real-shaped places file served by Atlas. A gap stays a gap."""
import json
import sqlite3

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from services.verso import findings as PF
from services.verso import placemap as PM
from services.verso.app import create_app
from services.verso.edge import EdgeSettings

MARK = "The 1945-46 report describes this person or firm as Jewish, a refugee or persecuted. Being named here is a lead, not a finding about their conduct."
BUNDLE = {"format": 1, "generation": "g", "exported_at": "x", "lead": "l", "hand_read": "h", "machine_reading": "m", "photo_link_label": "p", "records": [], "checks": [], "findings": [], "artifacts": [], "photo_links": []}
LAYERS = {"depot": "Wartime depots and collecting points", "museum": "Museums now", "owner": "Owners and dealers", "exit": "Sent from collecting points"}
PLACES = [("paris", "Paris", 48.86, 2.35, "FR", "town", "Q90", None), ("munich", "Munich", 48.14, 11.57, "DE", "town", "Q1726", None), ("aussee", "Alt Aussee", 47.65, 13.74, "AT", "depot", "Q1635896", "The salt mine."),
          ("ccp-munich", "Munich Central Collecting Point", 48.15, 11.57, "DE", "collecting", "Q571767", None), ("louvre", "Louvre, Paris", 48.86, 2.34, "FR", "museum", "Q19675", None), ("brest", "Brest", 48.39, -4.49, "FR", "town", "Q12193", None)]


def stop(record, step, layer, status, place, written, words, how, y0=None, y1=None, words_date=None, date_how=None, stated_from=None, stated_to=None, reason=None, country=None, together=0):
    return (record, step, layer, status, place, written, words, "Historique", how, reason, "fr", y0, y1, words_date, date_how, stated_from, stated_to, country, together)


NOTICE, CARD = "notice:MNR00234", "card:167367408"
STOPS = [
    stop(NOTICE, 0, "owner", "placed", "paris", "Paris", "Lemmers, Paris, 1941", "text", 1941, 1941, "1941", "stated", 1941, 1941),
    stop(NOTICE, 1, "owner", "placed", "munich", "Munich", "Dietrich, Munich, 1942", "text", 1942, 1942, "1942", "stated", 1942, 1942),
    stop(NOTICE, 2, "owner", "unresolved", None, "musée de Linz", "au musée de Linz", "text", 1942, 1942, "1942", "stated", 1942, 1942, "a museum that was planned and never built, so it has no site"),
    stop(NOTICE, 3, "depot", "placed", "ccp-munich", "Central Collecting Point de Munich", "enregistré au Central Collecting Point de Munich", "text", 1945, 1951, "No date", "place"),
    stop(NOTICE, 4, "owner", "placed", "louvre", "musée du Louvre", "attribué au musée du Louvre en 1950", "text", 1950, 1950, "1950", "stated", 1950, 1950),
    stop(NOTICE, 5, "owner", "placed", "brest", "Brest", "déposé à Brest en 1960", "text", 1960, 1960, "1960", "stated", 1960, 1960),
    stop(NOTICE, 6, "museum", "placed", "brest", "Brest", "musée des beaux-arts ; Brest", "field", 2026, 2026, "Held now", "now"),
    stop(CARD, 0, "depot", "placed", "aussee", "Aussee", "Depot: Aussee", "field", 1945, 1945, "By 25.6.45", "by", None, 1945),
    stop(CARD, 1, "depot", "placed", "ccp-munich", "Munich accession cards", "Series: Munich accession cards", "series", 1945, 1949, "Arrival 25.6.45, exit 1949", "machine", 1945, 1949),
    stop(CARD, 2, "exit", "broad", None, "France", "Exit 3-6.49 to France", "machine", 1949, 1949, "3-6.49", "machine", 1949, 1949, reason="France", country="FR"),
    stop("card:9", 0, "depot", "placed", "aussee", "ussee", "Depot: ussee", "field"),
]


def body(rid, kind, title, checks=()):
    return {"id": rid, "kind": kind, "kind_label": kind, "title": title, "artist": None, "source": {"name": "s", "ref": rid}, "fields": [], "numbers": [], "compare": {}, "images": [], "reading": [], "chain": None,
            "checks": list(checks), "size": [], "image_note": None, "unit": title}


def make(tmp_path, places=True, schema="1"):
    (tmp_path / "images").mkdir(exist_ok=True)
    (tmp_path / "findings.json").write_text(json.dumps(BUNDLE), encoding="utf-8")
    db = sqlite3.connect(tmp_path / "records.sqlite")
    db.executescript("""create table meta(key text primary key, value text);
        create table records(id text primary key, kind text, title text, artist text, source text, thumb text, body text);
        create table numbers(kind text, norm text, verbatim text, how text, record_id text, sentence text);
        create table confirmed(a text, b text, kind text, label text);
        create table finding_records(finding text, record_id text, position integer);""")
    for key, value in (("schema", "1"), ("generation", "g"), ("exported_at", "x"), ("lead", "l"), ("machine_reading", "m"), ("photo_link_label", "p"), ("counts", json.dumps({"kinds": []}))):
        db.execute("insert into meta values(?,?)", (key, value))
    named = {"check": "dealer-named", "outcome": "finding", "mentions": [{"name": "Bachstitz", "persecuted": True, "mark": MARK}, {"name": "Haberstock", "persecuted": False}]}
    for rid, kind, title, checks in ((NOTICE, "notice", "Portrait du prince", [named]), (CARD, "card", "Portrait of Prince Adalbert", ()), ("card:9", "card", "Cows", ())):
        record = body(rid, kind, title, checks)
        db.execute("insert into records values(?,?,?,?,?,?,?)", (rid, kind, title, None, json.dumps(record["source"]), None, json.dumps(record)))
    db.commit()
    db.close()
    if not places:
        return
    db = sqlite3.connect(tmp_path / "places.sqlite")
    db.executescript("""create table meta(key text primary key, value text not null);
        create table places(id text primary key, name text, lat real, lon real, country text, kind text, qid text, note text);
        create table stops(id integer primary key, record_id text, step integer, layer text, status text, place_id text, written text, words text, field text, how text, reason text, lang text,
            y0 integer, y1 integer, date_words text, date_how text, stated_from integer, stated_to integer, country text, together integer);
        create table joins(a text, b text, kind text, why text);
        create table unresolved(written text, layer text, status text, reason text, n integer);""")
    counts = {"places": 6, "statements": {"placed": 9, "broad": 1, "unresolved": 1}, "written_forms": {"placed": 9, "unresolved": 1}, "joins": 1, "by_how": {}}
    for key, value in (("schema", schema), ("generation", "g"), ("exported_at", "x"), ("now", "2026"), ("counts", json.dumps(counts)), ("layers", json.dumps(LAYERS)), ("how", json.dumps({"text": "t"})), ("measured", json.dumps({"text": "47 of 50"}))):
        db.execute("insert into meta values(?,?)", (key, value))
    db.executemany("insert into places values(?,?,?,?,?,?,?,?)", PLACES)
    db.executemany("insert into stops(record_id,step,layer,status,place_id,written,words,field,how,reason,lang,y0,y1,date_words,date_how,stated_from,stated_to,country,together) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", STOPS)
    db.execute("insert into joins values(?,?,?,?)", (NOTICE, CARD, "link", "Wikidata item Q1 states MNR 234 and Munich number 769, and the size agrees within 2 cm."))
    db.execute("insert into unresolved values('musée de Linz','owner','unresolved','a museum that was planned and never built, so it has no site',1)")
    db.commit()
    db.close()


def client(tmp_path):
    return TestClient(create_app(edge=EdgeSettings(), findings=PF.Settings(tmp_path), provenance_chat=APIRouter()))


@pytest.fixture()
def api(tmp_path):
    make(tmp_path)
    return client(tmp_path)


def test_no_places_file_is_a_404_not_an_empty_map(tmp_path):
    make(tmp_path, places=False)
    c = client(tmp_path)
    for path in ("places", "years", "unresolved", "place/paris", "route/card:9"):
        assert c.get(f"/api/atlas/provenance/map/{path}").status_code == 404


def test_a_file_of_another_schema_says_so(tmp_path):
    make(tmp_path, schema="2")
    answer = client(tmp_path).get("/api/atlas/provenance/map/places")
    assert answer.status_code == 500 and "schema" in answer.json()["detail"]


def test_places_count_records_and_never_show_an_unresolved_name(api):
    d = api.get("/api/atlas/provenance/map/places").json()
    by = {p["id"]: p for p in d["places"]}
    assert set(by) == {"paris", "munich", "aussee", "ccp-munich", "louvre", "brest"}
    assert by["aussee"]["counts"] == {"depot": 2} and by["brest"]["counts"] == {"museum": 1, "owner": 1}
    assert (d["shown"], d["total"], d["undated"], d["hidden"]) == (9, 9, 2, 0)


def test_a_row_dated_only_by_its_place_counts_as_having_no_date(api):
    all_off = api.get("/api/atlas/provenance/map/places?undated=0").json()
    assert (all_off["undated"], all_off["shown"], all_off["hidden"]) == (2, 7, 2)
    war = api.get("/api/atlas/provenance/map/places?from=1945&to=1951&undated=0").json()
    assert next(p for p in war["places"] if p["id"] == "ccp-munich")["counts"]["depot"] == 1
    shown = api.get("/api/atlas/provenance/map/places?from=1945&to=1951&undated=1").json()
    assert next(p for p in shown["places"] if p["id"] == "ccp-munich")["counts"]["depot"] == 2


def test_a_window_keeps_statements_whose_years_touch_it(api):
    d = api.get("/api/atlas/provenance/map/places?from=1939&to=1945&undated=0").json()
    assert {p["id"] for p in d["places"]} == {"paris", "munich", "aussee", "ccp-munich"}
    assert d["hidden"] == d["total"] - d["shown"] > 0
    with_undated = api.get("/api/atlas/provenance/map/places?from=1939&to=1945&undated=1").json()
    assert next(p for p in with_undated["places"] if p["id"] == "aussee")["counts"]["depot"] == 2


def test_layers_filter_and_an_unknown_layer_is_refused(api):
    d = api.get("/api/atlas/provenance/map/places?layers=museum").json()
    assert [p["id"] for p in d["places"]] == ["brest"]
    assert api.get("/api/atlas/provenance/map/places?layers=").json()["places"] == []
    assert api.get("/api/atlas/provenance/map/places?layers=none").json()["places"] == []
    assert api.get("/api/atlas/provenance/map/places?layers=nothing").status_code == 422


def test_years_count_only_statements_with_a_date_of_their_own(api):
    years = {y["year"]: y["counts"] for y in api.get("/api/atlas/provenance/map/years").json()["years"]}
    assert 2026 not in years and years[1945] == {"depot": 1}


def test_a_record_counts_once_at_a_place_whichever_layers_name_it(api):
    d = api.get("/api/atlas/provenance/map/places").json()
    brest = next(p for p in d["places"] if p["id"] == "brest")
    assert brest["counts"] == {"museum": 1, "owner": 1} and brest["total"] == 1


def test_a_place_lists_records_with_the_words_and_the_mark_first(api):
    d = api.get("/api/atlas/provenance/map/place/paris").json()
    assert d["total"] == 1 and d["place"]["qid"] == "Q90"
    row = d["rows"][0]
    assert row["title"] == "Portrait du prince" and row["statements"][0]["words"] == "Lemmers, Paris, 1941" and row["statements"][0]["how"] == "text"
    assert row["marks"] == [f"Bachstitz: {MARK}"] and row["route"] is True
    assert api.get("/api/atlas/provenance/map/place/nowhere").status_code == 404


def test_a_place_shows_how_its_name_was_written(api):
    d = api.get("/api/atlas/provenance/map/place/aussee?undated=1").json()
    assert {w["written"]: w["n"] for w in d["written"]} == {"Aussee": 1, "ussee": 1}


def test_the_route_of_mnr_234_is_paris_munich_alt_aussee_munich_paris_with_gaps_as_gaps(api):
    d = api.get(f"/api/atlas/provenance/map/route/{NOTICE}").json()
    placed = [s["place_id"] for s in d["stops"] if s["status"] == "placed"]
    assert placed == ["paris", "munich", "aussee", "ccp-munich", "ccp-munich", "louvre", "brest", "brest"]
    assert [(s["from_place"], s["to_place"], s["kind"]) for s in d["segments"]] == [
        ("paris", "munich", "line"), ("munich", "aussee", "gap"), ("aussee", "ccp-munich", "line"), ("ccp-munich", "louvre", "line"), ("louvre", "brest", "gap")]
    assert d["segments"][1]["from_year"] == 1942 and d["segments"][1]["to_year"] == 1945
    assert d["joined"][0]["id"] == CARD and "Wikidata item Q1" in d["joined"][0]["why"]
    assert d["marks"] == [f"Bachstitz: {MARK}"]
    assert any(s["status"] == "unresolved" and s["written"] == "musée de Linz" for s in d["stops"])


def test_a_route_reads_the_same_from_either_record(api):
    one = api.get(f"/api/atlas/provenance/map/route/{NOTICE}").json()
    other = api.get(f"/api/atlas/provenance/map/route/{CARD}").json()
    assert [s["id"] for s in one["stops"]] == [s["id"] for s in other["stops"]]


def test_a_mark_stays_when_a_record_is_taken_off_the_route(api):
    d = api.get(f"/api/atlas/provenance/map/route/{CARD}?leave={NOTICE}").json()
    assert d["marks"] == [f"Bachstitz: {MARK}"]


def test_a_join_never_runs_on_through_a_second_record(tmp_path):
    make(tmp_path)
    db = sqlite3.connect(tmp_path / "places.sqlite")
    db.execute("insert into joins values(?,?,?,?)", ("notice:MNR00999", CARD, "link", "another notice that claims the card"))
    db.commit()
    db.close()
    c = client(tmp_path)
    assert [j["id"] for j in c.get(f"/api/atlas/provenance/map/route/{NOTICE}").json()["joined"]] == [CARD]
    assert c.get(f"/api/atlas/provenance/map/route/{CARD}").json()["joined"] == []


def test_of_two_twin_cards_one_is_drawn_from_whichever_record_is_opened(tmp_path):
    make(tmp_path)
    db = sqlite3.connect(tmp_path / "places.sqlite")
    db.execute("insert into joins values(?,?,?,?)", (CARD, "card:9", "twin", "These two cards write the same number and subject: 769 Aussee 678."))
    db.commit()
    db.close()
    c = client(tmp_path)
    routes = [c.get(f"/api/atlas/provenance/map/route/{rid}").json() for rid in (NOTICE, CARD, "card:9")]
    assert [s["id"] for s in routes[0]["stops"]] == [s["id"] for s in routes[1]["stops"]] == [s["id"] for s in routes[2]["stops"]]
    assert not any(s["record_id"] == "card:9" for s in routes[0]["stops"])
    assert next(j for j in routes[0]["joined"] if j["id"] == "card:9")["repeats"] is True
    assert routes[2]["repeated"] is True


def test_a_stop_from_a_read_with_record_can_be_left_out(api):
    d = api.get(f"/api/atlas/provenance/map/route/{NOTICE}?leave={CARD}").json()
    assert "aussee" not in [s["place_id"] for s in d["stops"]]
    assert d["joined"][0]["drawn"] is False


def test_the_card_finds_the_notice_too(api):
    d = api.get(f"/api/atlas/provenance/map/route/{CARD}").json()
    assert d["joined"][0]["id"] == NOTICE


def test_an_unknown_record_is_a_404(api):
    assert api.get("/api/atlas/provenance/map/route/card:nope").status_code == 404


def row(place, n, status="placed", start=None, end=None, how="stated", country=None, record="r", together=0, step=None):
    return {"place_id": place, "n": n, "status": status, "stated_from": start, "stated_to": end, "date_how": how, "country": country, "place": {"country": country}, "record_id": record, "together": together, "step": n if step is None else step}


def kinds(rows):
    return [s["kind"] for s in PM.segments(rows)]


def test_a_line_needs_both_dates_and_nothing_between():
    assert kinds([row("a", 1, start=1941, end=1941), row("b", 2, start=1942, end=1942)]) == ["line"]
    assert kinds([row("a", 1, start=1941, end=1941), row("b", 2, start=1943, end=1943)]) == ["gap"]


def test_a_step_with_no_place_between_two_stops_breaks_the_line():
    assert kinds([row("a", 1, start=1941, end=1941), row(None, None, "none", 1941, 1941), row("b", 2, start=1942, end=1942)]) == ["between"]


def test_a_place_that_could_not_be_placed_breaks_the_line():
    assert kinds([row("a", 1, start=1941, end=1941), row(None, None, "unresolved", 1941, 1941), row("b", 2, start=1942, end=1942)]) == ["unplaced"]


def test_a_country_between_two_stops_holds_the_line_only_when_the_next_stop_lies_in_it():
    france = row(None, None, "broad", 1949, 1949, country="FR")
    assert kinds([row("a", 1, start=1949, end=1949), france, row("b", 2, start=1950, end=1950, country="FR")]) == ["line"]
    assert kinds([row("a", 1, start=1949, end=1949), france, row("b", 2, start=1950, end=1950, country="DE")]) == ["between"]
    assert kinds([row("a", 1, start=1949, end=1949), row(None, None, "broad", 1949, 1949), row("b", 2, start=1950, end=1950, country="US")]) == ["between"]


def test_towns_one_step_names_at_once_are_not_joined():
    assert kinds([row("a", 1, start=1941, end=1941), row("b", 2, start=1941, end=1941, together=1)]) == ["together"]


def test_two_records_in_one_year_say_nothing_of_the_order_within_it():
    assert kinds([row("a", 1, start=1946, end=1946, record="x"), row("b", 2, start=1946, end=1946, record="y")]) == ["overlap"]
    assert kinds([row("a", 1, start=1946, end=1946, record="x"), row("b", 2, start=1946, end=1946, record="x")]) == ["line"]
    assert kinds([row("a", 1, start=1945, end=1945, record="x"), row("b", 2, start=1946, end=1946, record="y")]) == ["line"]


def test_a_line_never_reverses_a_record_own_order():
    assert kinds([row("a", 1, start=1946, end=1946, step=5), row("b", 2, start=1946, end=1946, step=3)]) == ["overlap"]


def test_stops_whose_dates_overlap_are_never_joined():
    assert kinds([row("a", 1, start=1945, end=1949), row("b", 2, end=1945, how="by")]) == ["overlap"]
    assert kinds([row("a", 1, start=1945, end=1949), row("b", 2, start=1946, end=1946)]) == ["overlap"]


def test_a_stop_with_no_date_is_joined_to_nothing():
    assert kinds([row("a", 1), row("b", 2, start=1942, end=1942)]) == ["undated"]
    assert kinds([row("a", 1, start=1942, end=1942), row("b", 2)]) == ["undated"]


def test_by_a_year_after_a_stop_is_a_gap_not_a_line():
    assert kinds([row("a", 1, start=1944, end=1944), row("b", 2, end=1945, how="by")]) == ["gap"]


def test_rows_at_one_place_count_as_one_stop_lasting_to_the_latest_date():
    rows = [row("a", 1, start=1945, end=1949), row("a", 1), row("b", 2, start=1950, end=1950)]
    assert [(s["kind"], s["from_year"]) for s in PM.segments(rows)] == [("line", 1949)]


def test_stops_keep_date_order_with_by_first_and_place_dates_last():
    rows = [{"date_how": "place", "stated_from": None, "stated_to": None, "y0": 1945, "step": 0}, {"date_how": "by", "stated_from": None, "stated_to": 1945, "y0": 1945, "step": 1},
            {"date_how": "machine", "stated_from": 1945, "stated_to": 1945, "y0": 1945, "step": 2}, {"date_how": "now", "stated_from": 2026, "stated_to": 2026, "y0": 2026, "step": 3}]
    ordered = sorted(PM.order_keys(rows, 0, 2026), key=lambda r: r["_key"])
    assert [r["date_how"] for r in ordered] == ["by", "machine", "place", "now"]


def test_an_undated_row_stays_after_the_row_its_record_puts_before_it():
    rows = [{"date_how": "stated", "stated_from": 1941, "stated_to": 1941, "y0": 1941, "step": 0}, {"date_how": None, "stated_from": None, "stated_to": None, "y0": None, "step": 1},
            {"date_how": "stated", "stated_from": 1950, "stated_to": 1950, "y0": 1950, "step": 2}]
    assert [r["step"] for r in sorted(PM.order_keys(rows, 0, 2026), key=lambda r: r["_key"])] == [0, 1, 2]
