"""What a reader sees of a work: sentences, names, prices and marks, and the numbers that must not move."""
import json
import os
import re
from pathlib import Path

import pytest

from services.verso import findings as PF, placemap as PM, reader as R, workbench as W, works as WK


def text(segs):
    return "".join(next(iter(s.values())) for s in segs)


def test_names_and_prices_come_from_the_english_by_rule():
    s = "The painting was bought for 150,000 F from Jean Metthey, Paris, on 21 May 1941, by Maria Almas Dietrich, who resold it for 12,000 RM to the Linz museum."
    segs = R.segments(s)
    assert text(segs) == s
    assert [x["p"] for x in segs if "p" in x] == ["150,000 F", "12,000 RM"]
    assert {x["b"] for x in segs if "b" in x} == {"Jean Metthey", "Maria Almas Dietrich", "the Linz museum"}


def test_a_sentence_with_no_name_or_price_is_plain():
    s = "It was registered there under a number."
    assert R.segments(s) == [{"t": s}]


def test_a_month_is_not_a_name():
    assert not [x for x in R.segments("Sold in Paris from June to December 1941.") if "b" in x]


def test_footnotes_and_trailing_semicolons_go():
    assert R.tidy("il est transporté (1);") == "Il est transporté."


def test_bold_never_crosses_a_sentence_and_takes_the_whole_name():
    assert not [x for x in R.segments("It went to Alt Aussee. It was registered.") if "b" in x and "." in x["b"]]
    assert [x["b"] for x in R.segments("Sent to Alt Aussee. It was registered.") if "b" in x] == ["Alt Aussee"]
    assert not [x for x in R.segments("Given by the Office des Biens et Intérêts Privés in 1950.") if "b" in x]
    assert not [x for x in R.segments("Sent to the Commission for Art Recovery.") if "b" in x]
    assert not [x for x in R.segments("Sold to Samuel H. Kress Foundation, New York.") if "b" in x]
    assert not [x for x in R.segments("Sold to Jean Paris.", skip=frozenset({"paris"})) if "b" in x]


def test_the_rail_shows_only_the_date_the_sentence_states():
    s = "It was in the Paris trade during the war of 1939-1945 (Ananoff, 1976)."
    assert R.rail_date("1939 to 1976", s, 1939, True) == "1939"
    assert R.rail_date("1976", s, 1976, True) == ""
    assert R.sentence_date("Sold on 13-14 December 1858.", 1858) == "13–14 Dec. 1858"
    assert R.rail_date("1935 to 1937", "Robert Lebel, Paris", 1935, False) == "1935 to 1937"
    assert R.rail_date("4.7.45", "It was transported to Munich on 8 February 1946.", 1945, True) == "8 Feb. 1946"
    assert R.rail_date("by 22.10.45", "It was put into safekeeping at Alt Aussee.", None, True) == "By 22 Oct. 1945"
    assert R.rail_date("1950 to 1959", "Deposited in 1950, then deposited elsewhere in 1959.", 1950, True) == "1950"
    assert R.rail_date("1959 to 1995", "It was deposited from 1959 to 1995.", 1959, True) == "1959 to 1995"
    assert R.rail_date("1907 to 1933", "Occupied by a daughter of Javal, who died in 1907 and 1933 respectively.", 1907, True) == ""
    assert R.year_after_place("attribué au Louvre en 1950, déposé au musée de Mâcon par arrêté du 8 avril 1954", "Mâcon") == 1954


def test_two_places_of_one_sentence_are_dotted():
    q = _quote("Acquis chez Rochlitz, Paris, par Haberstock, Berlin, en 1940.")
    assert R._one_sale({"quotes": [q]}, {"quotes": [q]})
    assert not R._one_sale({"quotes": [q]}, {"quotes": [_quote("Autre.")]})
    trip = _quote("Vendu à Paris puis transporté à Berlin.")
    assert not R._one_sale({"quotes": [trip]}, {"quotes": [trip]})


def test_a_row_can_carry_more_than_one_note():
    assert [k["key"] for k in R.known_in("Sold by Maria Almas Dietrich to the Linz museum.")] == ["almas", "linz"]


def test_a_missing_translations_file_is_an_error_and_a_gap_in_it_is_not(tmp_path):
    with pytest.raises(R.ReaderError, match="translations-en.json"):
        R.Reader(tmp_path).english
    (tmp_path / R.TRANSLATIONS).write_text("{}", encoding="utf-8")
    assert R.Reader(tmp_path).sentence([_quote("Acheté à Lyon.")], _stop(1, "paris", 1941))[:2] == ("Acheté à Lyon.", "fr")


def test_notes_are_only_the_known_names():
    keys = {k["key"] for k in R.KNOWN}
    assert keys == {"almas", "haberstock", "linz", "goering", "aussee", "ccp", "err", "mnr"}
    assert all(k["url"].startswith("https://") and k["source"] for k in R.KNOWN)
    assert [k["key"] for k in R.known_in("Sold by Karl Haberstock to the Linz museum.")] == ["haberstock", "linz"]
    assert R.known_in("Sold by Jean Metthey.") == []
    assert R.known_in("At the Central Collecting Point of Wiesbaden.") == []


def test_artists_read_as_a_reader_says_them():
    assert R.display_artist("COURBET Gustave") == "Gustave Courbet"
    assert R.display_artist("BOUCHER François") == "François Boucher"
    assert R.display_artist("Pablo Picasso") == "Pablo Picasso"


def test_card_dates_read_as_dates():
    assert R.nice_date("by 15.7.45") == "By 15 July 1945"
    assert R.nice_date("30.10.46") == "30 Oct. 1946"
    assert R.sentence_date("Sold on 21 May 1941 and again in 1943.", 1941) == "21 May 1941"


def _km(a, b):
    return WK.km(a, b)


PLACES = {k: {"id": k, "name": n, "lat": la, "lon": lo, "kind": ki} for k, n, la, lo, ki in [("paris", "Paris", 48.85667, 2.35222, "town"), ("louvre", "Louvre, Paris", 48.8606, 2.3376, "museum"), ("nimes", "Nîmes", 43.84, 4.36, "town")]}


def _stop(n, place, year=None, **kw):
    return {"n": n, "place": PLACES[place], "year": year, "span": None, "now": False, "war": False, "paper": None, "since": None, "since_n": None, "quotes": [], "year_words": str(year) if year else None, "status": "placed", **kw}


def test_one_mark_per_place_and_no_mark_for_paperwork_elsewhere():
    stops = [_stop(1, "paris", 1941), _stop(2, "nimes", 1946), _stop(3, "louvre", 1950, paper="attribué"), _stop(4, "paris", 1960), _stop(5, "nimes", now=True, since=1946, since_n=2)]
    marks, of = R.place_marks(stops, _km)
    assert [m["name"] for m in marks] == ["Paris", "Nîmes"]
    assert of == {1: 1, 2: 2, 4: 1, 5: 2} and marks[0]["dates"] == "1941, 1960" and marks[1]["dates"] == "1946 to today"


def _quote(words, lang="fr", field="Historique"):
    return {"record_id": "notice:x", "words": words, "written": None, "lang": lang, "field": field, "how": "text", "date_words": None}


def test_a_sentence_with_no_translation_stays_in_french(tmp_path):
    (tmp_path / R.TRANSLATIONS).write_text(json.dumps({"Vendu à Paris.": "Sold in Paris."}), encoding="utf-8")
    r = R.Reader(tmp_path)
    assert r.sentence([_quote("Vendu  à Paris.")], _stop(1, "paris", 1941))[:2] == ("Sold in Paris.", "en")
    assert r.sentence([_quote("Acheté à Lyon.")], _stop(1, "paris", 1941))[:2] == ("Acheté à Lyon.", "fr")
    assert r.sentence([_quote("Sold 1941", lang=None, field="Ownership step")], _stop(1, "paris", 1941))[:2] == ("Sold 1941", "en")


BUNDLE = os.environ.get("ATLAS_PROOF_FINDINGS")


@pytest.fixture(scope="module")
def real():
    if not BUNDLE:
        pytest.skip("Set ATLAS_PROOF_FINDINGS to the real findings folder to hold the numbers.")
    root = Path(BUNDLE)
    rs = W.RecordStore(root / "records.sqlite")
    return WK.WorkIndex(PM.PlaceStore(root / "places.sqlite", rs), rs, reader=R.Reader(root))


def test_the_1943_numbers_hold(real):
    d = real.year(1943)
    assert d["placed"] == {"dated": 3566, "museum": 46249, "rule": 48156}
    assert sum(d["placed"].values()) == 97971 and d["works"] == 173644


def test_the_counts_for_more_with_are_notices_that_name_them(real):
    assert len(real.reader.named(real.records)["almas-dietrich"]) == 85


def test_a_search_for_a_dealer_finds_paintings(real):
    d = real.listing("Haberstock", "", 0, 6)
    assert d["total"] >= 40 and all(x["picture"] for x in d["items"])
