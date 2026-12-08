"""The map as a search tool. A one-year range must be the year answer, for every year."""
import csv
import io
import os
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from services.verso import placemap as PM, reader as R, workbench as W, works as WK
from services.verso.workfilter import NO_YEAR, WORK_KINDS, Filter, csv_safe

from test_works import OPENED, build

BUNDLE = os.environ.get("ATLAS_PROOF_FINDINGS")


@pytest.fixture
def index(tmp_path):
    build(tmp_path)
    records = W.RecordStore(tmp_path / "records.sqlite")
    return WK.WorkIndex(PM.PlaceStore(tmp_path / "places.sqlite", records), records, opened=OPENED)


@pytest.fixture(scope="module")
def real():
    if not BUNDLE:
        pytest.skip("Set ATLAS_PROOF_FINDINGS to the real findings folder to hold the numbers.")
    root = Path(BUNDLE)
    records = W.RecordStore(root / "records.sqlite")
    return WK.WorkIndex(PM.PlaceStore(root / "places.sqlite", records), records, reader=R.Reader(root))


def assert_one_year_is_the_year_answer(index):
    d = index.data()
    finder = d["finder"]
    names = ("dated", "museum", "rule", "stopped", "rule_card")
    for year in range(WK.TIME_MIN, d["now"] + 1):
        counts = finder.counts(Filter(y0=year, y1=year))
        cells = d["years"][year - WK.TIME_MIN]
        got = {}
        for i, pid in enumerate(finder.place_ids):
            row = [int(counts[name][i]) for name in names]
            if any(row):
                got[pid] = row
        assert got == {pid: list(c) for pid, c in cells.items() if any(c)}, year
        answer = finder.answer(Filter(y0=year, y1=year), "title", False, 0, 1)
        placed = sum(c[0] + c[1] + c[2] for c in cells.values())
        assert answer["located"] == placed, year                    # a work is at one place in one year
        assert sum(p["works"] for p in answer["places"]) == placed, year
        assert {p["id"]: p["works"] for p in answer["places"]} == {pid: c[0] + c[1] + c[2] for pid, c in cells.items() if c[0] + c[1] + c[2]}, year


def test_a_one_year_range_is_the_year_answer_in_every_year(index):
    assert_one_year_is_the_year_answer(index)


def test_all_127_years_on_the_real_export(real):
    assert_one_year_is_the_year_answer(real)
    assert real.data()["now"] - WK.TIME_MIN + 1 == 127


def test_1943_on_the_real_export(real):
    a = real.finder().answer(Filter(y0=1943, y1=1943), "title", False, 0, 1)
    assert a["located"] == 97971
    assert len(real.data()["works"]) == 173644
    counts = real.finder().counts(Filter(y0=1943, y1=1943))
    assert (int(counts["dated"].sum()), int(counts["museum"].sum()), int(counts["rule"].sum())) == (3566, 46249, 48156)


def test_a_range_counts_a_work_at_a_place_once_if_there_in_any_year(index):
    d = index.data()
    finder = d["finder"]
    a, b = 1930, 1950
    by_place: dict[str, set[int]] = {}
    for w, work in enumerate(d["works"]):
        end = WK.closing_run(work.trail, d["collecting"])
        for y in range(a, b + 1):
            found = WK.position(work.trail, y, d["opened"], end)
            if found and found[1] != "stopped":
                by_place.setdefault(found[0].place, set()).add(w)
    got = finder.answer(Filter(y0=a, y1=b), "title", False, 0, 1)
    assert {p["id"]: p["works"] for p in got["places"]} == {k: len(v) for k, v in by_place.items()}
    assert got["located"] == len(set().union(*by_place.values()))


def test_filters_by_how_narrow_to_that_support(index):
    finder = index.finder()
    wide = finder.answer(Filter(y0=1944, y1=1944), "title", False, 0, 1)
    narrow = finder.answer(Filter(y0=1944, y1=1944, how=("dated", "museum")), "title", False, 0, 1)
    counts = finder.counts(Filter(y0=1944, y1=1944))
    assert narrow["located"] == int(counts["dated"].sum() + counts["museum"].sum())
    assert narrow["located"] <= wide["located"]


def test_a_selected_place_narrows_the_list_and_keeps_the_other_places_for_the_map(index):
    finder = index.finder()
    everything = finder.answer(Filter(), "title", False, 0, 200)
    top = everything["places"][0]
    one = finder.answer(Filter(place=top["id"]), "title", False, 0, 200)
    assert one["located"] == top["works"]
    assert one["place_count"] == 1
    assert one["selected"]["id"] == top["id"]
    assert len(one["places"]) == len(everything["places"])
    assert one["no_place"] == 0


def test_a_record_with_no_place_is_listed_and_is_not_counted_at_a_place(index):
    finder = index.finder()
    a = finder.answer(Filter(), "title", False, 0, 200)
    assert a["works"]["total"] == a["located"] + a["no_place"]
    assert finder.answer(Filter(y0=1940), "title", False, 0, 200)["no_place"] == 0


def test_sorting_puts_blanks_last_both_ways(index):
    finder = index.finder()
    for desc in (False, True):
        items = finder.answer(Filter(), "first", desc, 0, 200)["works"]["items"]
        years = [i["first"] for i in items]
        known = [y for y in years if y is not None]
        assert years[:len(known)] == known
        assert known == sorted(known, reverse=desc)


def test_most_documented_comes_first(index):
    finder = index.finder()
    items = finder.answer(Filter(), "stops", True, 0, 200)["works"]["items"]
    assert len(items) > 1
    stops = [int(finder.stops[finder.of_record[i["id"]]]) if i["id"] in finder.of_record else 0 for i in items]
    assert stops == sorted(stops, reverse=True)


def test_best_match_uses_the_search_rank_and_needs_a_search(index, monkeypatch):
    finder = index.finder()
    works = index.data()["works"]
    good, poor = works[0].records[0], works[1].records[0]
    monkeypatch.setattr(index.records, "text_scores", lambda expression: {poor: -1.0, good: -9.0})
    # Each listed work says why it is listed: a record's own words around the match, and which record.
    said = {"where": "Notice text", "snippet": "sold to \x02anything\x03 in 1941"}
    monkeypatch.setattr(index.records, "matched_words", lambda q, ids: {good: said} if good in ids else {})
    ranked = finder.answer(Filter(q="anything"), "rank", False, 0, 200)["works"]["items"]
    assert [i["id"] for i in ranked] == [works[0].main, works[1].main]
    assert ranked[0]["matched"] == {"record": good, **said} and ranked[1]["matched"] is None
    # A number named by its kind is looked for in no text: the row says the number, with its kind, as the record writes it.
    monkeypatch.setattr(index.records, "matched_words", lambda q, ids: pytest.fail("no text is searched for a named number"))
    items = finder.answer(Filter(q="MNR 188"), "title", False, 0, 5)["works"]["items"]
    assert items and all(i["matched"]["where"] == "MNR number" and i["matched"]["snippet"] == "\x02MNR 188\x03" and i["exact"] for i in items)
    with pytest.raises(ValueError):
        finder.answer(Filter(), "rank", False, 0, 10)


def test_the_list_follows_the_map_and_the_totals_do_not(index):
    finder = index.finder()
    whole = finder.answer(Filter(), "title", False, 0, 200)
    world = finder.answer(Filter(), "title", False, 0, 200, box=(-180, -90, 180, 90))
    assert world["works"]["total"] == whole["located"] and world["located"] == whole["located"]
    p = whole["places"][0]
    one = finder.answer(Filter(), "title", False, 0, 200, box=(p["lon"], p["lat"], p["lon"], p["lat"]))
    assert one["located"] == whole["located"]
    assert one["works"]["total"] >= p["works"]


def test_each_option_counts_what_choosing_it_gives(index):
    finder = index.finder()
    facets = finder.answer(Filter(y0=1944, y1=1944), "title", False, 0, 1)["facets"]
    for name in ("dated", "museum", "rule"):
        assert facets["how"][name] == finder.answer(Filter(y0=1944, y1=1944, how=(name,)), "title", False, 0, 1)["located"]
    for name, n in facets["source"].items():
        assert n == finder.answer(Filter(y0=1944, y1=1944, source=(name,)), "title", False, 0, 1)["located"]
    for name, n in facets["kind"].items():
        assert n == finder.answer(Filter(y0=1944, y1=1944, kind=(name,)), "title", False, 0, 1)["located"]


def test_bad_values_are_refused_not_ignored(index):
    finder = index.finder()
    for bad in (Filter(y0=1950, y1=1940), Filter(y0=1200), Filter(how=("guess",)), Filter(source=("x",)), Filter(kind=("x",))):
        with pytest.raises(ValueError):
            finder.answer(bad, "title", False, 0, 10)
    with pytest.raises(ValueError):
        finder.answer(Filter(place="nowhere"), "title", False, 0, 10)
    with pytest.raises(ValueError):
        finder.answer(Filter(), "colour", False, 0, 10)


def test_the_csv_holds_the_whole_result_and_the_record_ids(index):
    finder = index.finder()
    a = finder.answer(Filter(), "title", False, 0, 1)
    rows = list(csv.reader(io.StringIO("".join(finder.csv_works(Filter(), "title", False)))))
    assert rows[0] == ["title", "artist", "name_in_archive_catalogue", "first_year_as_read", "last_year_as_read", "last_place", "source", "work_id", "record_ids", "page", "munich_number"]
    assert len(rows) - 1 == a["works"]["total"]
    assert all(r[8] and r[9] == f"/provenance/work/{r[7]}" for r in rows[1:])
    # A card's name is its catalogue name, never its artist: the catalogue files some cards under the presumed owner.
    cards = [r for r in rows[1:] if r[7].startswith("card:")]
    assert cards and any(r[2] and not r[1] for r in cards) and not any(r[1] and r[2] for r in rows[1:])
    places = list(csv.reader(io.StringIO("".join(finder.csv_places(Filter())))))
    assert len(places) - 1 == len(a["places"])


def test_a_cell_cannot_run_as_a_formula():
    assert csv_safe("=SUM(A1)") == "'=SUM(A1)"
    assert csv_safe("Paris") == "Paris"
    assert csv_safe(1943) == 1943


def test_spans_are_compact(index):
    finder = index.finder()
    assert finder.s_start.dtype == np.int16 and finder.s_work.dtype == np.int32


def test_nothing_of_the_show_is_left():
    assert not hasattr(WK, "FOLLOW")
    assert not hasattr(WK.WorkIndex, "follow")


def test_a_search_on_the_real_export_ranks_the_named_person_first(real):
    items = real.finder().answer(Filter(q="Haberstock"), "rank", False, 0, 50)["works"]["items"]
    assert len(items) == 50
    assert sum("haberstock" in (i["artist"] or i["catalogue_name"] or "").lower() for i in items) > 0


def test_a_name_on_a_record_is_a_person_or_nothing():
    assert WK.clean_name("Haberstock, Karl") == "Haberstock, Karl"
    assert WK.clean_name("Goudstikker, J (deceased) (see the mark on this record)") == "Goudstikker, J"
    for leftover in ("Chalon, 1911", "Gustave, coll. de l'artiste", "Rothschild, [Blank]", "Nazionale, Museo", "Petschur, Kloster", "Collection"):
        assert WK.clean_name(leftover) == "", leftover


def test_the_strip_runs_from_the_earliest_year_with_bars_that_suit_the_span(index):
    finder = index.data()["finder"]
    view = finder.view(Filter(), None)
    assert view["timeline"]["bins"][0]["start"] == finder.first_year
    assert view["timeline"]["bins"][-1]["end"] == finder.now
    assert len(view["timeline"]["bins"]) <= 26


def test_only_works_where_a_check_found_two_records_differ(index):
    # The filter follows the work page's rule: a work that holds one of the finding's records, unless the finding's
    # first record is another record of a kind the work also holds.
    finder = index.finder()
    works = index.data()["works"]
    with pytest.raises(ValueError):
        finder.answer(Filter(differ=True), "title", False, 0, 10)      # not loaded: say so, never an empty list
    a, b = works[0], works[1]
    other = f"{a.records[0].split(':')[0]}:not-in-this-work"
    finder.mark_differ([("number-size", [a.records[0], "wikidata:Qnowhere"]), ("number-artist", [other, b.records[0]])], KINDS)
    finder.differences_of = lambda records: []
    got = finder.answer(Filter(differ=True), "title", False, 0, 200)["works"]["items"]
    kinds_b = {r.split(":")[0] for r in b.records}
    expected = {a.main} | ({b.main} if other.split(":")[0] not in kinds_b else set())
    assert {i["id"] for i in got} == expected
    finder.differ_mask = None
    finder.differences_of = None


#: The kinds of difference, as the service names them (services/atlas/app.py RECORDS_DIFFER).
KINDS = ("ledger-dates", "ledger-price", "mnr-number-agrees", "number-artist", "number-object-kind", "number-size")


def marked(index):
    """The fixture's first works, each with differences of its own kinds; the work page's sentences stood in by one per finding."""
    finder = index.finder()
    works = index.data()["works"]
    said = {}
    findings = []
    for n, (work, kinds) in enumerate(zip(works[:4], (("number-size",), ("number-artist", "number-size"), ("ledger-price",), KINDS))):
        for kind in kinds:
            findings.append((kind, [work.records[0]]))
            said.setdefault(work.records[0], []).append({"check": kind, "text": f"Work {n}: {kind} differs."})
    finder.mark_differ(findings, KINDS)
    finder.differences_of = lambda records: [d for r in records for d in said.get(r, [])]
    return finder


def test_one_kind_of_difference_is_a_part_of_any_difference_and_the_kinds_make_it_whole(index):
    finder = marked(index)
    def listed(f):
        return {i["id"] for i in finder.answer(f, "title", False, 0, 200)["works"]["items"]}
    anything = listed(Filter(differ=True))
    union = set()
    for kind in KINDS:
        some = listed(Filter(differs=kind))
        assert some <= anything, kind
        assert listed(Filter(differ=True, differs=kind)) == some, kind      # a kind chosen is that kind, old link or not
        union |= some
    assert union == anything and anything


def test_beside_each_kind_of_difference_the_works_choosing_it_gives(index):
    finder = marked(index)
    facets = finder.answer(Filter(), "title", False, 0, 1)["facets"]["differs"]
    assert set(facets) == {"any", *KINDS}
    # What choosing it lists: the works, located or not (the list holds both).
    assert facets["any"] == finder.answer(Filter(differ=True), "title", False, 0, 1)["works"]["total"]
    for kind in KINDS:
        assert facets[kind] == finder.answer(Filter(differs=kind), "title", False, 0, 1)["works"]["total"], kind
    # Another filter staying as it is: the counts follow it.
    narrowed = finder.answer(Filter(y0=1944, y1=1944), "title", False, 0, 1)["facets"]["differs"]
    for kind in KINDS:
        assert narrowed[kind] == finder.answer(Filter(y0=1944, y1=1944, differs=kind), "title", False, 0, 1)["located"], kind


def test_no_such_kind_of_difference_is_refused(index):
    finder = marked(index)
    with pytest.raises(ValueError, match="No such kind of difference"):
        finder.answer(Filter(differs="war-gap"), "title", False, 0, 10)


def test_a_listed_work_says_what_differs_only_under_that_filter(index):
    finder = marked(index)
    plain = finder.answer(Filter(), "title", False, 0, 200)["works"]["items"]
    assert not any("differs" in i for i in plain)
    anything = finder.answer(Filter(differ=True), "title", False, 0, 200)["works"]["items"]
    assert anything and all(i["differs"] for i in anything)
    every = next(i for i in anything if len(i["differs"]) == 3)       # the work with all six kinds: three, and the rest counted
    assert every["differs_more"] == len(KINDS) - 3
    sized = finder.answer(Filter(differs="number-size"), "title", False, 0, 200)["works"]["items"]
    assert sized and all([d["check"] for d in i["differs"]] == ["number-size"] and i["differs_more"] == 0 for i in sized)
    rows = list(csv.reader(io.StringIO("".join(finder.csv_works(Filter(differs="number-size"), "title", False)))))
    assert rows[0][-1] == "differences" and all(r[-1] for r in rows[1:])
    assert len(rows) - 1 == finder.answer(Filter(differs="number-size"), "title", False, 0, 1)["works"]["total"]


def held_now_by(works) -> dict[str, set[str]]:
    """Straight from the trails: for each place, the works whose "now" step is there."""
    out: dict[str, set[str]] = {}
    for work in works:
        now = next((s for s in reversed(work.trail) if s.how == "now"), None)
        if now is not None:
            out.setdefault(now.place, set()).add(work.main)
    return out


def ids(answer) -> set[str]:
    return {i["id"] for i in answer["works"]["items"]}


def test_held_by_keeps_only_the_works_a_record_says_that_place_holds_now(index):
    finder = index.finder()
    by = held_now_by(index.data()["works"])
    assert by, "the test data holds works held now"
    for place, works in by.items():
        got = finder.answer(Filter(held=place), "title", False, 0, 200)
        assert ids(got) == works, place
        assert got["works"]["total"] == len(works)


def test_held_by_and_a_kind_of_place_give_the_works_that_are_both(index):
    finder = index.finder()
    depot = ids(finder.answer(Filter(kind=("depot",)), "title", False, 0, 200))
    assert depot
    for place in held_now_by(index.data()["works"]):
        held = ids(finder.answer(Filter(held=place), "title", False, 0, 200))
        both = ids(finder.answer(Filter(held=place, kind=("depot",)), "title", False, 0, 200))
        assert both == held & depot, place
    assert any(held & depot for held in (ids(finder.answer(Filter(held=p), "title", False, 0, 200)) for p in held_now_by(index.data()["works"])))


def test_the_holders_leave_out_the_held_filter_and_count_what_choosing_one_gives(index):
    finder = index.finder()
    by = held_now_by(index.data()["works"])
    names = {p["id"]: p["name"] for p in finder.all_places}
    holders = finder.answer(Filter(), "title", False, 0, 1)["holders"]
    assert {h["id"]: h["works"] for h in holders} == {p: len(w) for p, w in by.items()}
    assert all(h["name"] == names[h["id"]] for h in holders)
    # Museums first, then a town a record names as the holder's place, each marked.
    assert holders == sorted(holders, key=lambda h: (h["town"], -h["works"], h["name"]))
    assert all(h["town"] == (next(p for p in finder.all_places if p["id"] == h["id"])["kind"] == "town") for h in holders)
    one = holders[0]["id"]
    assert finder.answer(Filter(held=one), "title", False, 0, 1)["holders"] == holders
    for h in finder.answer(Filter(kind=("depot",)), "title", False, 0, 1)["holders"]:
        assert h["works"] == finder.answer(Filter(kind=("depot",), held=h["id"]), "title", False, 0, 1)["works"]["total"]


def test_an_unknown_holder_is_refused(index):
    with pytest.raises(ValueError, match="No such holder."):
        index.finder().answer(Filter(held="nowhere"), "title", False, 0, 10)


def test_every_pair_of_places_reads_the_same_from_both_ends_on_the_real_export(real):
    from test_works import assert_every_pair_reads_the_same_from_both_ends
    pairs = assert_every_pair_reads_the_same_from_both_ends(real)
    assert pairs > 1000


def test_neuschwanstein_and_alt_aussee_on_the_real_export(real):
    # The numbers of 2026-11-10: every work a card's Depot field places at the depot counts there, year or no year.
    now = real.data()["now"]
    for pid, placed in (("neuschwanstein", 2993), ("aussee", 16489), ("ccp-munich", None)):
        page = real.place(pid, now, 0, 1)
        located = real.finder().answer(Filter(place=pid), "title", False, 0, 1)["located"]
        assert located == page["named"], pid
        if placed is not None:
            assert page["named"] == placed
        if pid != "ccp-munich":
            munich = {p["id"]: p["n"] for p in page["next"]["places"]}["ccp-munich"]
            back = {p["id"]: p["n"] for p in real.place("ccp-munich", now, 0, 1)["before"]["places"]}[pid]
            assert munich == back <= page["named"], pid
    # Alt Aussee to Munich was 16,477 one way and 16,475 the other before the one list of moves (MNR 945, 301, 250, 802).
    assert {p["id"]: p["n"] for p in real.place("aussee", now, 0, 1)["next"]["places"]}["ccp-munich"] == 16478
    a = real.finder().answer(Filter(), "title", False, 0, 1)
    # The Works list with no kind of record chosen lists works only; the 33,298 records on no work are one filter away.
    assert (a["works_only"], a["loose_records"], a["works"]["total"]) == (173644, 0, 173644)
    assert real.finder().answer(Filter(loose=True), "title", False, 0, 1)["works"]["total"] == int(real.finder().unjoined.sum()) == 33298


def test_a_row_under_a_place_filter_says_which_place_matched_in_the_records_words(index):
    finder = index.finder()
    places = index.data()["places"]
    kinds = sorted({p["kind"] for p in places.values()})
    seen = 0
    for kind in kinds:
        for item in finder.answer(Filter(kind=(kind,)), "title", False, 0, 200)["works"]["items"]:
            why = item["placed"]
            if why is None:
                continue
            seen += 1
            assert places[why["place_id"]]["kind"] == kind and why["record"] in item["records"]
            assert not (why["undated"] and why["date_words"])       # "no date on the record" is never said beside a date
    assert seen
    for pid in finder.place_ids:
        for item in finder.answer(Filter(place=pid), "title", False, 0, 200)["works"]["items"]:
            assert item["placed"] is not None and item["placed"]["place_id"] == pid, (pid, item["id"])
    assert all("placed" not in item for item in finder.answer(Filter(), "title", False, 0, 5)["works"]["items"])


def test_the_rows_of_neuschwanstein_print_the_cards_words_on_the_real_export(real):
    items = real.finder().answer(Filter(place="neuschwanstein", how=("undated",)), "title", False, 0, 200)["works"]["items"]
    assert len(items) == 176
    # The card's own spelling stays ("Depot: N'schwanst"); one French notice places a work there too, in its own sentence.
    assert all(i["placed"]["undated"] and i["placed"]["date_words"] is None and i["placed"]["words"] for i in items)
    assert sum(i["placed"]["words"].startswith("Depot: ") for i in items) >= 170


# ---------- kinds of record the site was not written for ----------

SALE, LOT, LOT_A, RULING = "sale:D-51", "sale_lot:D-51:0001", "sale_lot:D-51:0002[a]", "ruling:R-7"
SALE_NOTE = "An auction sale and its lots, as the catalogue states them."


def add_new_kinds(tmp_path):
    """One auction sale with a stop at its city, two of its lots (one id with brackets), and a kind no code names."""
    import json
    import sqlite3

    from test_works import STOP_COLUMNS, stop
    db = sqlite3.connect(tmp_path / "records.sqlite")
    db.execute("insert into meta values('sale_note', ?)", (SALE_NOTE,))
    rows = ((SALE, "sale", "Auction sale, 1930 to 1945", "Kunsthaus Lempertz, Cologne, 1930-03-20, D-51", []),
            (LOT, "sale_lot", "Auction lot, 1930 to 1945", "Landscape", [{"label": "Sale", "value": SALE}, {"label": "Seller as stated", "value": "A collector"}]),
            (LOT_A, "sale_lot", "Auction lot, 1930 to 1945", "Still life", [{"label": "Sale", "value": SALE}, {"label": "Buyer as stated", "value": "A dealer"}]),
            (RULING, "ruling", "Restitution panel ruling", "A ruling", []))
    for rid, kind, label, title, fields in rows:
        body = {"id": rid, "kind": kind, "kind_label": label, "title": title, "artist": None, "source": {"name": label, "ref": rid.split(":", 1)[1]}, "fields": fields,
                "numbers": [], "compare": {}, "images": [], "reading": [], "chain": None, "checks": [], "size": [], "image_note": None, "unit": title}
        if kind == "ruling":
            body["source"].update({"licence": "CC BY 4.0", "note": "Summary by the panel.", "credit": "Restitution panel"})
        db.execute("insert into records values(?,?,?,?,?,?,?)", (rid, kind, title, None, json.dumps(body["source"]), None, json.dumps(body)))
    db.execute('create virtual table if not exists search using fts5(record_id unindexed, title, people, numbers, text, tokenize="unicode61 remove_diacritics 2")')
    db.execute("insert into search values(?,?,?,?,?)", (RULING, "A ruling", "", "", "The panel recommends restitution of the painting."))
    db.commit()
    db.close()
    db = sqlite3.connect(tmp_path / "places.sqlite")
    db.execute("insert into places values(?,?,?,?,?,?,?,?)", ("cologne", "Cologne", 50.94, 6.96, "DE", "town", "Q365", None))
    db.execute(f"insert into stops({STOP_COLUMNS}) values({','.join('?' * 19)})",
               stop(SALE, 0, "sale", "cologne", "Cologne", "Kunsthaus Lempertz, Cologne", "Sale", "field", 1930, 1930, "1930-03-20", "stated", 1930, 1930))
    db.commit()
    db.close()


@pytest.fixture
def both(tmp_path):
    """The fixture export as it was, and the same with the new kinds added."""
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    build(old)
    build(new)
    add_new_kinds(new)
    out = []
    for root in (old, new):
        records = W.RecordStore(root / "records.sqlite")
        out.append(WK.WorkIndex(PM.PlaceStore(root / "places.sqlite", records), records, opened=OPENED))
    return out


def test_a_sale_or_a_lot_is_never_a_work_and_the_works_count_holds(both):
    old, new = both
    assert len(new.data()["works"]) == len(old.data()["works"]) == new.finder().base
    assert new.work_of(SALE) is None and new.work_of(LOT) is None
    whole_old, whole_new = old.finder().answer(Filter(), "title", False, 0, 1), new.finder().answer(Filter(), "title", False, 0, 1)
    assert whole_new["works_only"] == whole_old["works_only"]
    # The sale names a city, yet it is listed as a record of its kind and counted at no place.
    assert whole_new["places"] == whole_old["places"] and "cologne" not in {p["id"] for p in whole_new["places"]}


def test_the_kinds_of_record_come_from_the_export_with_its_own_words(both):
    _, new = both
    sources = new.finder().sources
    assert list(sources)[:6] == ["card", "museum", "notice", "wikidata", "ledger", "photo"]
    assert sources["sale"] == "Auction sale, 1930 to 1945" and sources["sale_lot"] == "Auction lot, 1930 to 1945" and sources["ruling"] == "Restitution panel ruling"
    facets = new.finder().answer(Filter(), "title", False, 0, 1)["facets"]["source"]
    assert facets["sale_lot"] == 2 and facets["sale"] == 1 and facets["ruling"] == 1
    listed = {s["kind"]: s for s in new.config()["sources"]}
    assert listed["sale_lot"]["label"] == "Auction lot, 1930 to 1945" and listed["sale_lot"]["work"] is False and listed["sale_lot"]["works"] == 0
    assert listed["card"]["work"] is True


def test_a_filter_to_auction_lots_gives_exactly_the_lots_each_led_by_its_kind(both):
    _, new = both
    a = new.finder().answer(Filter(source=("sale_lot",)), "title", False, 0, 50)
    assert {i["id"] for i in a["works"]["items"]} == {LOT, LOT_A}
    assert a["works_only"] == 0 and a["records_by_kind"] == {"sale_lot": 2}
    assert all(i["work"] is False and i["kind_label"] == "Auction lot, 1930 to 1945" for i in a["works"]["items"])
    # The lots of one sale, by the sale's id; a sale named any other way, or one the export does not hold, is refused.
    assert {i["id"] for i in new.finder().answer(Filter(sale=SALE), "title", False, 0, 50)["works"]["items"]} == {LOT, LOT_A}
    with pytest.raises(ValueError, match="No such sale."):
        new.finder().answer(Filter(sale="sale:D-0"), "title", False, 0, 50)
    with pytest.raises(ValueError):
        new.finder().answer(Filter(sale="D-51"), "title", False, 0, 50)


def test_the_counts_split_the_records_by_kind(both):
    old, new = both
    # A list with no kind of record chosen holds works only; choosing the kinds lists their records, split by kind.
    assert new.finder().answer(Filter(), "title", False, 0, 1)["records_by_kind"] == {}
    a = new.finder().answer(Filter(source=("sale", "sale_lot", "ruling")), "title", False, 0, 1)
    assert a["records_by_kind"] == {"sale": 1, "sale_lot": 2, "ruling": 1}
    assert a["loose_records"] == sum(a["records_by_kind"].values()) and a["works_only"] == 0


def test_a_lots_page_opens_its_sale_and_a_sale_opens_its_lots(both):
    _, new = both
    lot = new.work(LOT_A)
    assert lot["is_work"] is False and lot["kind_label"] == "Auction lot, 1930 to 1945"
    section = lot["file"]["records"][0]
    assert section["kind_note"] == SALE_NOTE
    sale_fact = next(f for f in section["facts"] if f["label"] == "Sale")
    # The sale opens by its id and shows its title, never the id.
    assert sale_fact["record"] == SALE and sale_fact["value"] == "Kunsthaus Lempertz, Cologne, 1930-03-20, D-51"
    assert next(f for f in section["facts"] if f["label"] == "Buyer as stated")["value"] == "A dealer"
    sale = new.work(SALE)
    assert sale["is_work"] is False and sale["lots"] == {"sale": SALE, "count": 2}
    assert [s["place"]["id"] for s in sale["stops"] if s["place"]] == ["cologne"]


def test_an_id_with_brackets_round_trips_through_the_record_and_work_pages(tmp_path):
    from urllib.parse import quote

    from test_placemap import client
    build(tmp_path)
    add_new_kinds(tmp_path)
    c = client(tmp_path)
    got = c.get("/api/atlas/provenance/records/" + quote(LOT_A, safe=""))
    assert got.status_code == 200 and got.json()["id"] == LOT_A
    assert c.get("/api/atlas/provenance/works/work/" + quote(LOT_A, safe="")).json()["id"] == LOT_A
    lots = c.get("/api/atlas/provenance/works/filter", params={"sale": SALE, "limit": 10}).json()
    assert {i["id"] for i in lots["works"]["items"]} == {LOT, LOT_A}


def test_a_search_finds_a_record_of_a_kind_no_code_names_and_its_page_prints_what_the_source_says(both):
    _, new = both
    found = new.records.search("recommends", kind="", offset=0, limit=10)
    assert [r["id"] for r in found["text"]] == [RULING] and found["text"][0]["match"]["where"] == "Record"
    assert new.records.matched_words("recommends", [RULING])[RULING]["where"] == "Record"
    section = new.work(RULING)["file"]["records"][0]
    assert (section["licence"], section["source_note"], section["credit"]) == ("CC BY 4.0", "Summary by the panel.", "Restitution panel")
    assert new.work(RULING)["is_work"] is False and new.work(RULING)["kind_label"] == "Restitution panel ruling"


# ---------- one count, why each row is listed, holders by name, lots in order, the year rule said ----------

NOTED = "ruling:R-8"


def searchable(tmp_path):
    """The fixture export with the new kinds, and search rows that put a word or a number in a known field of a record."""
    import json
    import sqlite3
    build(tmp_path)
    add_new_kinds(tmp_path)
    db = sqlite3.connect(tmp_path / "records.sqlite")
    db.executemany("insert into search values(?,?,?,?,?)", [
        (LOT, "Landscape", "A collector", "", "Landscape"),
        ("card:500", "Cows", "Friedlaender, F", "8562 Aussee 3809 B,gaden 3809", "lot 5082, as <em>Two cows</em> in a field"),
        ("card:600", "Landscape", "Rubens, P P", "2399", "an old label reads 8562 Stock 77777")])
    db.executemany("insert into numbers values(?,?,?,?,?,null)", [("depot", "b,gaden3809", "B,gaden 3809", "stated", "card:500"),
                                                                 ("stock", "77777", "Stock 77777", "stated", "card:600")])
    # A record whose source repeats one paragraph as its note and its credit.
    source = {"name": "Restitution panel ruling", "ref": "R-8", "licence": "CC BY 4.0", "note": "Summary by the panel.", "credit": "Summary by the panel."}
    body = {"id": NOTED, "kind": "ruling", "kind_label": "Restitution panel ruling", "title": "Another ruling", "artist": None, "source": source, "fields": [], "numbers": [], "compare": {},
            "images": [], "reading": [], "chain": None, "checks": [], "size": [], "image_note": None, "unit": "Another ruling"}
    db.execute("insert into records values(?,?,?,?,?,?,?)", (NOTED, "ruling", "Another ruling", None, json.dumps(source), None, json.dumps(body)))
    db.commit()
    db.close()
    records = W.RecordStore(tmp_path / "records.sqlite")
    return WK.WorkIndex(PM.PlaceStore(tmp_path / "places.sqlite", records), records, opened=OPENED)


def csv_rows(finder, f, sort="title", desc=False):
    return list(csv.reader(io.StringIO("".join(finder.csv_works(f, sort, desc)))))


def test_the_counts_above_a_list_add_up_to_its_pager_and_its_file(tmp_path):
    finder = searchable(tmp_path).finder()
    for f in (Filter(), Filter(q="landscape"), Filter(q="8562"), Filter(source=("sale_lot",)), Filter(source=("card", "sale")), Filter(y0=1944, y1=1944), Filter(sale=SALE)):
        a = finder.answer(f, "title", False, 0, 200)
        assert a["works_only"] + a["loose_records"] == a["works"]["total"], f
        assert a["loose_records"] == sum(a["records_by_kind"].values()), f
        assert len(csv_rows(finder, f)) - 1 == a["works"]["total"], f
        # Each option beside a filter counts what choosing it lists.
        for kind, n in a["facets"]["source"].items():
            assert n == finder.answer(replace(f, source=(kind,)), "title", False, 0, 1)["works"]["total"], (f, kind)
    # The Works list with no kind of record chosen lists works only: the header, the pager and the file say one number.
    whole = finder.answer(Filter(), "title", False, 0, 1)
    assert whole["loose_records"] == 0 and whole["works"]["total"] == whole["works_only"] == finder.base == whole["located"] + whole["no_place"]


def test_a_search_lists_works_first_then_other_records(tmp_path):
    finder = searchable(tmp_path).finder()
    for sort, desc in (("title", False), ("title", True), ("rank", False)):
        items = finder.answer(Filter(q="landscape"), sort, desc, 0, 50)["works"]["items"]
        assert [i["work"] for i in items] == sorted((i["work"] for i in items), reverse=True) and {i["id"] for i in items if not i["work"]} >= {LOT}, sort      # a card joined to no work is listed with the other records too


def test_a_number_stated_exactly_comes_first_with_its_kind(tmp_path):
    finder = searchable(tmp_path).finder()
    # Descending titles would put "Landscape" (card:600, the digits in a text) before "Cows" (card:500, the Munich number).
    a = finder.answer(Filter(q="8562"), "title", True, 0, 50)
    items = a["works"]["items"]
    assert a["exact"] >= 1 and [i["exact"] for i in items] == sorted((i["exact"] for i in items), reverse=True)
    exact = next(i for i in items if "card:500" in i["records"])
    partial = next(i for i in items if "card:600" in i["records"])
    assert exact["exact"] and not partial["exact"]
    assert exact["matched"]["where"] == "Munich number" and "\x02" in exact["matched"]["snippet"]


def test_a_row_names_the_field_and_kind_of_record_its_match_is_in(tmp_path):
    index = searchable(tmp_path)
    found = index.records.matched_words("collector", [LOT])[LOT]
    assert (found["where"], found["kind_label"], found["snippet"]) == ("Seller as stated", "Auction lot", "A \x02collector\x03")
    # Numbers are labelled by their kind, never run together.
    numbers = index.records.matched_words("3809", ["card:500"])["card:500"]
    assert numbers["snippet"] == "Munich number 8562 Aussee \x023809\x03 · Depot number B,gaden \x023809\x03"
    # A record's markup is never printed.
    text = index.records.matched_words("two", ["card:500"])["card:500"]
    assert "<" not in text["snippet"] and "\x02Two\x03" in text["snippet"]
    item = next(i for i in index.finder().answer(Filter(q="collector"), "title", False, 0, 10)["works"]["items"] if i["id"] == LOT)
    assert item["matched"]["where"] == "Seller as stated"


def test_the_file_says_why_each_row_is_in_it(tmp_path):
    finder = searchable(tmp_path).finder()
    rows = csv_rows(finder, Filter(q="collector"))
    head = rows[0]
    assert head[-3:] == ["munich_number", "matched_in", "matched_words"]
    lot = next(r for r in rows[1:] if r[7] == LOT)
    assert lot[head.index("matched_in")] == "Auction lot, Seller as stated" and lot[head.index("matched_words")] == "A collector"
    placed = csv_rows(finder, Filter(kind=("depot",)))
    assert placed[0][-3:] == ["placed_at", "placed_words", "placed_date_as_written"] and any(r[-3] and r[-2] for r in placed[1:])
    # The Munich numbers a row's records state, every file.
    cows = next(r for r in csv_rows(finder, Filter()) if "card:500" in r[8].split())
    assert "8562 Aussee 3809" in cows[10].split("; ")


def test_a_holder_is_named_by_its_name_in_any_case_and_an_empty_screen_says_what_it_holds(index):
    finder = index.finder()
    holder = finder.answer(Filter(), "title", False, 0, 1)["holders"][0]
    by_id = finder.answer(Filter(held=holder["id"]), "title", False, 0, 200)
    by_name = finder.answer(Filter(held=holder["name"].upper()), "title", False, 0, 200)
    assert ids(by_id) == ids(by_name) and by_name["held"] == {"id": holder["id"], "name": holder["name"], "works": by_id["works"]["total"]}
    # With another filter that leaves nothing, the answer still names the holder and what it holds with no other filter.
    narrowed = finder.answer(Filter(held=holder["id"], y0=finder.first_year, y1=finder.first_year), "title", False, 0, 1)
    assert narrowed["held"]["name"] == holder["name"] and narrowed["held"]["works"] == by_id["works"]["total"]
    with pytest.raises(ValueError, match="No such holder."):
        finder.answer(Filter(held="No such museum"), "title", False, 0, 1)


def test_the_lots_of_a_sale_in_lot_order(both):
    _, new = both
    finder = new.finder()
    assert [i["id"] for i in finder.answer(Filter(sale=SALE), "lot", False, 0, 10)["works"]["items"]] == [LOT, LOT_A]
    assert [i["id"] for i in finder.answer(Filter(sale=SALE), "lot", True, 0, 10)["works"]["items"]] == [LOT_A, LOT]


def test_sources_give_the_records_own_licence_credit_and_the_kinds_note(tmp_path):
    index = searchable(tmp_path)
    listed = {s["kind"]: s for s in index.config()["sources"]}
    assert listed["ruling"]["licences"] == [{"name": "CC BY 4.0", "records": 2}]
    assert listed["sale_lot"]["note"] == SALE_NOTE and listed["sale"]["note"] == SALE_NOTE
    # One paragraph is printed once: the credit that repeats the note is left out.
    section = index.work(NOTED)["file"]["records"][0]
    assert section["source_note"] == "Summary by the panel." and section["credit"] is None


def test_a_year_filter_says_which_rows_are_in_the_years_by_rule(index):
    finder = index.finder()
    f = Filter(y0=1943, y1=1943, kind=("depot",))
    a = finder.answer(f, "title", False, 0, 200)
    rows = csv_rows(finder, f)
    assert rows[0][-1] == "years_from"
    assert a["by_rule"] == sum(r[-1] == "rule" for r in rows[1:]) > 0
    ruled = [i["placed"] for i in a["works"]["items"] if i["placed"] and i["placed"]["years_from"] == "rule"]
    assert ruled and all(p["rule"] in ("by", "place") and p["rule_from"] is not None for p in ruled)
    assert all(p["rule"] is None for i in a["works"]["items"] if (p := i["placed"]) and p["years_from"] == "record")
    # No years chosen: nothing is in them by rule, and no row says so.
    plain = finder.answer(Filter(kind=("depot",)), "title", False, 0, 200)
    assert plain["by_rule"] == 0 and all("years_from" not in (i["placed"] or {}) for i in plain["works"]["items"])


def test_a_number_kind_no_code_names_is_named_from_its_own_word(tmp_path):
    assert W.number_name("goupil") == "Goupil record number"
    assert W.number_name("stock") == "Stock number" and W.number_name("dealer_stock") == "Dealer stock number"
    index = searchable(tmp_path)
    found = index.records.search("77777", kind="", offset=0, limit=10)
    assert [h["match"]["kind"] for h in found["numbers"]] == ["Stock number"]
    item = next(i for i in index.finder().answer(Filter(q="77777"), "title", False, 0, 10)["works"]["items"] if "card:600" in i["records"])
    assert item["exact"] and item["matched"]["where"] == "Stock number"


def test_a_work_listed_through_a_dated_step_is_not_counted_as_left_out_by_the_years(tmp_path):
    # Review 118, finding 1: a work with a dated step at one place in the chosen year and an undated step at another
    # is in the result, so the years leave it out nowhere and it is not counted as left out.
    import sqlite3

    from test_works import STOP_COLUMNS, card, dated, stop
    build(tmp_path)
    db = sqlite3.connect(tmp_path / "records.sqlite")
    card(db, "card:950", "Dated at one place, undated at another", None)
    db.commit()
    db.close()
    db = sqlite3.connect(tmp_path / "places.sqlite")
    db.executemany(f"insert into stops({STOP_COLUMNS}) values({','.join('?' * 19)})",
                   [stop("card:950", 0, "depot", "paris", "Paris", "Depot: Paris", "Depot", "field"), dated("card:950", 1, "grenoble", "Grenoble", "Grenoble, 1950", 1950)])
    db.commit()
    db.close()
    records = W.RecordStore(tmp_path / "records.sqlite")
    index = WK.WorkIndex(PM.PlaceStore(tmp_path / "places.sqlite", records), records, opened=OPENED)
    finder = index.finder()
    w = index.data()["of_record"]["card:950"]
    mine = finder.s_work == w
    assert ("paris", NO_YEAR) in {(finder.place_ids[int(p)], int(c)) for p, c in zip(finder.s_place[mine], finder.s_code[mine])}
    f = Filter(y0=1950, y1=1950)
    a = finder.answer(f, "title", False, 0, 500)
    assert w < finder.base and "card:950" in {i["id"] for i in a["works"]["items"]}
    _, chosen, _, _ = finder._resolve(f)
    undated = set(np.unique(finder.s_work[finder.s_code == NO_YEAR]).tolist())
    assert w in undated and a["no_year"] == len(undated - set(np.flatnonzero(chosen).tolist()))
    # Only the record's own dates chosen: a step with no date is not what that filter lists, so it leaves out none.
    assert finder.answer(replace(f, how=("dated",)), "title", False, 0, 1)["no_year"] == 0


def test_the_works_list_holds_works_and_the_records_no_work_joins_are_one_filter_away(tmp_path):
    # Review 118, finding 4: the default list is works only; the records of the kinds that form works that no work
    # joins are counted and listed by their own filter, and the two add up to what every such kind reaches.
    index = searchable(tmp_path)
    finder = index.finder()
    whole = finder.answer(Filter(), "title", False, 0, 1)
    loose = finder.answer(Filter(loose=True), "title", False, 0, 500)
    assert whole["works"]["total"] == whole["works_only"] == finder.base
    assert loose["works"]["total"] == loose["loose_records"] == index.config()["unjoined"] > 0
    assert loose["works_only"] == 0 and all(not i["work"] and i["id"].split(":")[0] in WORK_KINDS for i in loose["works"]["items"])
    every = finder.answer(Filter(source=tuple(k for k in finder.sources if k in WORK_KINDS)), "title", False, 0, 1)
    assert whole["works"]["total"] + loose["works"]["total"] == every["works"]["total"]
    # The map, the strip and the file follow the filter: a record no work joins has no place.
    assert loose["places"] == [] and finder.view(Filter(loose=True), None)["works"] == 0
    assert len(csv_rows(finder, Filter(loose=True))) - 1 == loose["works"]["total"]


def test_an_unknown_place_or_sale_is_refused_by_the_list_the_map_and_the_file(index):
    finder = index.finder()
    for f in (Filter(place="nowhere"), Filter(sale="sale:NOPE")):
        for ask in (lambda: finder.answer(f, "title", False, 0, 1), lambda: finder.view(f, None), lambda: finder.csv_works(f, "title", False), lambda: finder.csv_places(f)):
            with pytest.raises(ValueError, match="No such"):
                ask()


def test_the_file_says_the_same_years_from_as_the_row(index):
    # Review 118, finding 7: the file's years_from is read from the step the row names.
    finder = index.finder()
    checked = 0
    for f in (Filter(y0=1943, y1=1943, kind=("depot",)), Filter(y0=1945, y1=1945, place="ccp-munich"), Filter(y0=1946, y1=1946, place="ccp-munich")):
        a = finder.answer(f, "title", False, 0, 500)
        rows = csv_rows(finder, f)
        assert rows[0][-1] == "years_from"
        said = {r[7]: r[-1] for r in rows[1:]}
        for item in a["works"]["items"]:
            if item["placed"]:
                assert said[item["id"]] == item["placed"]["years_from"], (f, item["id"])
                checked += 1
    assert checked



def test_with_an_image_keeps_only_entries_whose_row_shows_one_and_the_count_beside_it_is_what_choosing_it_gives(tmp_path):
    index = searchable(tmp_path)
    finder = index.finder()
    assert finder.has_picture.any() and not finder.has_picture.all(), "the test data holds entries with an image and entries without"
    place = next(iter(held_now_by(index.data()["works"])))
    for f in (Filter(), Filter(q="landscape"), Filter(source=("card",)), Filter(source=("wikidata",)), Filter(y0=1944, y1=1944), Filter(kind=("depot",)), Filter(held=place), Filter(loose=True), Filter(sale=SALE)):
        whole = finder.answer(f, "title", False, 0, 200)
        only = finder.answer(replace(f, pic=True), "title", False, 0, 200)
        assert all(item["picture"] for item in only["works"]["items"]), f
        assert ids(only) == {item["id"] for item in whole["works"]["items"] if item["picture"]}, f
        assert whole["facets"]["picture"]["yes"] == only["works"]["total"] == only["facets"]["picture"]["yes"], f
        assert len(csv_rows(finder, replace(f, pic=True))) - 1 == only["works"]["total"], f
    whole, only = finder.answer(Filter(), "title", False, 0, 200), finder.answer(Filter(pic=True), "title", False, 0, 200)
    assert 0 < only["works"]["total"] < whole["works"]["total"]


def test_a_row_gives_the_numbers_its_records_state_and_none_read_from_a_link(tmp_path):
    import sqlite3
    build(tmp_path)
    db = sqlite3.connect(tmp_path / "records.sqlite")
    # One card states four numbers and carries a fifth that was only read from a link.
    db.executemany("insert into numbers values(?,?,?,?,?,null)", [("linz", "12", "12", "stated", "card:500"), ("inventory", "a1", "Inv. A1", "stated", "card:500"),
                                                                 ("depot", "b,gaden3809", "B,gaden 3809", "stated", "card:500"), ("linz", "999", "999 (linked)", "link", "card:500")])
    db.commit()
    db.close()
    records = W.RecordStore(tmp_path / "records.sqlite")
    finder = WK.WorkIndex(PM.PlaceStore(tmp_path / "places.sqlite", records), records, opened=OPENED).finder()
    items = finder.answer(Filter(), "title", False, 0, 200)["works"]["items"]
    row = next(item for item in items if "card:500" in item["records"])
    # The kinds in the order a file lists them, three at most, then how many more; the linked number is nowhere.
    assert [ref["kind"] for ref in row["refs"]] == ["inventory", "munich", "linz", "more"]
    assert [ref["value"] for ref in row["refs"]] == ["Inv. A1", "8562", "12", "+1"]
    assert all(ref["label"] for ref in row["refs"][:3])
    assert not any("999" in ref["value"] for item in items for ref in item["refs"])
    assert any(item["refs"] == [] for item in items), "a record that states no number has none"
    # A file of the whole result does not read the numbers.
    assert all("refs" not in item for item in finder.rows(range(finder.base)))


def test_titles_are_filed_by_their_first_letter_not_by_the_marks_before_it():
    from services.verso.workfilter import title_key
    titles = ['("humpen") tankard', "#light#", "13 coins", "apple", "(9 parts) armour", "zebra", "??", ""]
    assert sorted(titles, key=title_key) == ["apple", '("humpen") tankard', "#light#", "zebra", "13 coins", "(9 parts) armour", "??", ""]


def test_untitled_entries_are_last_from_a_to_z_and_from_z_to_a(index):
    for desc in (False, True):
        titles = [i["title"] for i in index.finder().answer(Filter(), "title", desc, 0, 10000)["works"]["items"]]
        blank = [not any(c.isalnum() for c in (t or "")) for t in titles]
        assert blank == sorted(blank), desc
