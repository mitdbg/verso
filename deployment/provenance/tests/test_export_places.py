"""Places: kept as written, resolved only from the reviewed list, and never guessed."""
import json
import sqlite3
from pathlib import Path

import pytest
import yaml

import export_places as P

REFERENCE = Path(P.__file__).resolve().parent / "reference" / "places.yaml"


def place(pid, name, country="DE", kind="town", **more):
    return {"id": pid, "name": name, "lat": 48.0, "lon": 11.0, "country": country, "kind": kind, **more}


LIST = {
    "needs_qualifier": ["frankfurt", "cambridge"],
    "planned": {"linz": "a museum that was planned and never built, so it has no site"},
    "measured": {"text": "x of 50"},
    "not_places": [{"name": "musée de Linz", "reason": "a museum that was planned and never built, so it has no site"}, {"name": "Führermuseum", "reason": "a museum that was planned and never built, so it has no site", "in_text": True},
                   {"name": "Jr", "reason": "part of a name"},
                   {"name": "Hochstadt", "reason": "more than one place has this name"}, {"name": "Documentation du Louvre", "reason": "a research office, not a stop"}],
    "regions": [{"name": "France", "country": "FR", "aliases": ["Prance"]}],
    "qualifiers": {"France": "FR", "Germany": "DE", "England": "GB", "MA": "US-MA", "TX": "US-TX", "Texas": "US-TX", "New York": "US-NY", "OH": "US-OH", "NY": "US-NY"},
    "places": [
        place("munich", "Munich", aliases=["munich", "munchen", "muenchen", "arcisstr"]),
        place("ccp-munich", "Munich Central Collecting Point", kind="collecting", aliases=[], free=["Central Collecting Point de Munich"], span=[1945, 1951]),
        place("ccp-wiesbaden", "Wiesbaden Central Collecting Point", kind="collecting", aliases=[], span=[1945, 1952]),
        place("ccp-marburg", "Marburg Central Collecting Point", kind="collecting", aliases=[], span=[1945, 1946]),
        place("aussee", "Alt Aussee", "AT", "depot", aliases=["aussee", "ussee"], free=["Alt Aussee"], span=[1943, 1945]),
        place("paris", "Paris", "FR", aliases=["paris", "faris"]),
        place("louvre", "Louvre, Paris", "FR", "museum", free=["musée du Louvre"], museums=["musée du Louvre, Paris"]),
        place("london", "London", "GB", aliases=["london"]),
        place("new-york", "New York", "US", state="US-NY", aliases=["new york"]),
        place("cleveland", "Cleveland", "US", state="US-OH", aliases=["cleveland"]),
        place("frankfurt-main", "Frankfurt am Main", aliases=["frankfurt", "frankfurt am main"]),
        place("frankfurt-oder", "Frankfurt (Oder)", aliases=["frankfurt"]),
        place("cambridge-gb", "Cambridge, England", "GB", aliases=["cambridge"]),
        place("cambridge-ma", "Cambridge, Massachusetts", "US", state="US-MA", aliases=["cambridge"]),
        place("fr-brest", "Brest", "FR", aliases=["brest"]),
        place("linz", "Linz", "AT", aliases=["linz"]),
    ],
}


@pytest.fixture()
def g():
    return P.Gazetteer(LIST)


def reader(g):
    return P.Reader(g)


def test_the_reviewed_list_loads_and_every_place_has_coordinates_and_a_source():
    data = yaml.safe_load(REFERENCE.read_text(encoding="utf-8"))
    list_ = P.Gazetteer(data)
    assert len(list_.places) > 500
    for row in data["places"]:
        assert row["qid"].startswith("Q"), row["id"]
        assert -90 <= row["lat"] <= 90 and -180 <= row["lon"] <= 180
    for needed in ("munich", "paris", "ccp-munich", "ccp-wiesbaden", "ccp-marburg", "aussee"):
        assert needed in list_.places
    assert list_.places["ccp-munich"].span == (1945, 1951)


def test_a_name_with_two_places_stays_unresolved_without_a_qualifier(g):
    assert g.town("Frankfurt").status == "unresolved"
    assert g.town("Frankfurt am Main").place.id == "frankfurt-main"
    assert g.town("Cambridge").status == "unresolved"
    assert g.town("Cambridge", "Mrs. Foo, Cambridge, MA, 1950").place.id == "cambridge-ma"
    assert g.town("Cambridge, England").place.id == "cambridge-gb"


def test_a_qualifier_that_contradicts_the_name_is_refused(g):
    assert g.town("Paris, Texas").status == "unresolved"
    assert "qualifier" in g.town("Paris, TX").reason
    assert g.town("Paris", "Mr. Smith, Paris, Texas").status == "unresolved"
    assert g.town("Paris, France").place.id == "paris"
    assert g.town("New York, New York").place.id == "new-york"


def test_a_second_town_after_a_comma_is_not_a_qualifier(g):
    assert g.town("London", "(M. Knoedler & Co., London, New York and Paris)").place.id == "london"


def test_a_country_is_too_broad_and_a_name_off_the_list_is_unresolved(g):
    assert g.town("France").status == "broad" and g.town("Prance").reason == "France"
    assert g.town("Nowhere").status == "unresolved"
    assert g.town("Jr.").reason == "part of a name"


def test_depot_spellings_and_munich_streets(g):
    assert g.depot("ussee").place.id == "aussee"
    assert g.depot("Mu. Holbeinstr").place.id == "munich"
    assert g.depot("Munchen Lenbachpl").place.id == "munich"
    assert g.depot("Arcisstr").place.id == "munich"
    assert g.depot("Hochstadt").status == "unresolved"
    assert g.depot("Dr Pressler").status == "unresolved"


def test_a_town_in_text_counts_only_where_the_sentence_sets_it_as_a_place(g):
    found = lambda text, lang="en": [h.place.id for _, _, h in g.read(text, lang) if h.status == "placed"]
    assert found("Merrill C. Berman, New York, NY") == ["new-york"]
    assert found("(Galerie Bruno Meissner, Paris), by 1975") == ["paris"]
    assert found("Paris Singer, by 1920") == []
    assert found("the Comte de Paris") == []
    assert found("une vente à Paris le 3 mars", "fr") == ["paris"]
    assert found("le Comte de Paris", "fr") == []
    assert found("transféré de Munich à Paris", "fr") == ["munich", "paris"]
    assert found("il est déposé au musée des Beaux-Arts de Brest en 1960", "fr") == ["fr-brest"]


def test_a_planned_museum_is_no_stop_at_its_town(g):
    hits = list(g.read("qui le revend pour 15 000 RM au musée de Linz (numéro 2225)", "fr"))
    assert [(h.status, h.reason) for _, _, h in hits] == [("unresolved", "a museum that was planned and never built, so it has no site")]
    assert list(g.read("dans le dossier du Service Études et Documentation du Louvre", "fr"))[0][2].status == "unresolved"


def test_a_museum_planned_at_a_town_is_no_stop_there_however_it_is_written(g):
    assert {h.status for _, _, h in g.read("sold to the Führermuseum, Linz, 1942", "en")} == {"unresolved"}
    assert [(h.status, h.reason[:8]) for _, _, h in g.read("purchased for the museum, at Linz, 1942", "en")] == [("unresolved", "a museum")]
    step = {**MUSEUM, "chain": {"entries": [{"step": {"date": "1942", "year": 1942, "text": "for the Führer, Linz", "place": "Linz"}}]}}
    assert reader(g).museum(step)[0].status == "unresolved"
    assert [h.place.id for _, _, h in g.read("il se trouve à Linz en 1950", "fr")] == ["linz"]
    assert [s.status for s in reader(g).card(card(reading=("x", "Arrival Date\n1.2.46\n5.6.47 to Linz\nHistory and Ownership:\n"))) if s.layer == "exit"] == ["placed"]


def test_a_name_the_rule_cannot_resolve_is_counted_not_dropped(g):
    r = reader(g)
    stops = r.museum({**MUSEUM, "source": {"name": "Cleveland Museum of Art", "ref": "1"}, "chain": {"entries": [{"step": {"date": None, "year": None, "text": "Bangel, Frankfurt", "place": None}}]}})
    assert (stops[0].status, stops[0].written, stops[0].reason) == ("unresolved", "Frankfurt", "more than one place has this name")


def test_towns_named_at_once_are_marked_as_one_step(g):
    stops = reader(g).museum({**MUSEUM, "chain": {"entries": [{"step": {"date": "c. 1941", "year": 1941, "text": "(M. Knoedler & Co., Paris, New York), c. 1941", "place": None}}]}})
    assert [(s.place, s.together) for s in stops[:2]] == [("paris", False), ("new-york", True)]
    field = reader(g).museum({**MUSEUM, "chain": {"entries": [{"step": {"date": "1941", "year": 1941, "text": "x", "place": "Paris and New York"}}]}})
    assert [s.together for s in field[:2]] == [False, True]
    apart = reader(g).museum({**MUSEUM, "chain": {"entries": [{"step": {"date": "1959", "year": 1959, "text": "sold through (Kennedy, Paris) to Mr. Mellon, New York", "place": None}}]}})
    assert [s.together for s in apart[:2]] == [False, False]


def test_a_town_after_and_is_read_with_the_one_before(g):
    stops = reader(g).museum({**MUSEUM, "chain": {"entries": [{"step": {"date": "1941", "year": 1941, "text": "(Knoedler, London and New York), 1941", "place": None}}]}})
    assert [(s.place, s.together) for s in stops[:2]] == [("london", False), ("new-york", True)]


def test_a_name_inside_a_number_is_no_stop(g):
    stops = reader(g).notice({**NOTICE, "fields": [{"label": "Historique", "value": "Il est transféré en 1945 au Central Collecting Point de Munich et enregistré sous le numéro 4307 (numéro Alt Aussee 295)."}]})
    assert [s.place for s in stops] == ["ccp-munich"]


def test_a_citation_in_square_brackets_is_not_a_stop(g):
    step = {**MUSEUM, "chain": {"entries": [{"step": {"date": "1895", "year": 1895, "text": "sold to John Smith, Chicago [letter to the museum, Paris, 1895]", "place": None}}]}}
    assert not any(s.place == "paris" for s in reader(g).museum(step))


def test_life_dates_and_numbers_are_no_year():
    assert [y for y, _ in P.years_in("Marchand (1886-1966), basé à Paris en 1941")] == [1941]
    assert P.years_in("enregistré sous le numéro 1818") == []


def test_a_semicolon_in_brackets_does_not_end_a_sentence():
    assert P.sentences("Vendu à Paris (Lugt 1; Paris, 1938). Puis à Londres.") == ["Vendu à Paris (Lugt 1; Paris, 1938).", "Puis à Londres."]


CARD_READING = ("Mun. / Classification / Property Card Art / 769 Aussee 678\nDepot possessor:\n", "Copies of cards\nArrival Date\nExit\n25.6.45,\n3-6.49 to France\nForwarded:\n194\nHistory and Ownership:\nMünchener Führerbau\n")


def card(rid="card:1", series="Munich accession cards", depot="Aussee", reading=CARD_READING, number="769 Aussee 678"):
    fields = [{"label": "Card number", "value": number}] + ([{"label": "Depot", "value": depot}] if depot else [])
    return {"id": rid, "kind": "card", "title": "Portrait", "artist": None, "source": {"name": "National Archives", "ref": f"Card {number}", "series": series}, "fields": fields,
            "reading": [{"image": i, "text": t} for i, t in enumerate(reading, 1)], "numbers": [], "size": [], "compare": {}, "chain": None}


def test_a_card_gives_its_depot_its_collecting_point_and_its_exit(g):
    stops = reader(g).card(card())
    assert [(s.layer, s.status, s.place, s.written) for s in stops] == [("depot", "placed", "aussee", "Aussee"), ("depot", "placed", "ccp-munich", "Munich accession cards"), ("exit", "broad", None, "France")]
    depot, point, leaving = stops
    assert (depot.y0, depot.stated_from, depot.stated_to, depot.date_how) == (1943, None, 1945, "by")
    assert (point.stated_from, point.stated_to, point.how) == (1945, 1949, "series")
    assert leaving.how == "machine" and leaving.words == "Exit 3-6.49 to France"


def test_a_depot_is_shown_from_its_first_year_up_to_the_arrival_date(g):
    depot = reader(g).card(card())[0]
    assert (depot.y0, depot.y1, depot.stated_from, depot.stated_to) == (1943, 1945, None, 1945)
    other = {**LIST, "places": [*LIST["places"], place("kogl", "Schloss Kogl", "AT", "depot", aliases=["kogl"])]}
    assert reader(P.Gazetteer(other)).card(card(depot="Kogl"))[0].y0 == P.WAR_START


def test_an_exit_dated_before_the_collecting_points_is_no_exit(g):
    stops = reader(g).card(card(reading=("x", "Arrival Date\n1.2.46\n5.6.42 to Paris\nHistory and Ownership:\n")))
    assert not any(s.layer == "exit" for s in stops)


def test_a_card_with_no_dates_is_dated_only_by_the_collecting_point(g):
    stops = reader(g).card(card(reading=("nothing here",)))
    assert stops[0].y0 is None
    assert (stops[1].y0, stops[1].y1, stops[1].stated_from, stops[1].date_how) == (1945, 1951, None, "place")


def test_an_exit_to_a_person_stays_unresolved_and_a_misreading_of_a_town_is_kept_as_written(g):
    r = reader(g)
    stops = r.card(card(reading=("x", "Arrival Date\n1.2.46\n5.6.47 to Dr. Hager\n6.7.47 to Faris\nHistory and Ownership:\n")))
    exits = [s for s in stops if s.layer == "exit"]
    assert [(s.status, s.written) for s in exits] == [("unresolved", "Dr"), ("placed", "Faris")]
    assert r.unresolved[("Dr", "exit", "unresolved", "not on the list")] == 1


NOTICE = {"id": "notice:MNR00234", "kind": "notice", "title": "Portrait", "artist": "KRUGER Franz", "source": {"name": "French MNR notice", "ref": "MNR 234"}, "reading": [], "numbers": [], "size": [[131.0, 104.0]], "compare": {}, "chain": None,
          "fields": [{"label": "Historique", "value": "Le tableau est acheté par l'intermédiaire de Lemmers, Paris, le 7 juillet 1941 par Maria Almas Dietrich, Munich, qui le revend en mars 1942 pour 15 000 RM au musée de Linz (numéro 2225) (1).\n\n"
                      "Le tableau est enregistré au Central Collecting Point de Munich sous le numéro 1758.\nLe tableau est attribué au musée du Louvre (département des Peintures) par l'Office en 1950 ;\nil est déposé au musée des Beaux-Arts de Brest en 1960 (2)."},
                     {"label": "Localisation", "value": "musée des beaux-arts ; Bretagne ; Finistère ; Brest"}, {"label": "Restitution", "value": "Restitué à Paris en 1999"}]}


def test_a_notice_keeps_its_order_and_marks_each_stop_as_read_from_text(g):
    stops = reader(g).notice(NOTICE)
    assert [(s.status, s.place or s.written) for s in stops] == [("placed", "paris"), ("placed", "munich"), ("unresolved", "musée de Linz"), ("placed", "ccp-munich"), ("placed", "louvre"), ("placed", "fr-brest"), ("placed", "fr-brest")]
    assert [s.how for s in stops[:6]] == ["text"] * 6
    assert stops[-1].date_how == "now" and stops[-1].field == "Localisation"
    assert (stops[3].y0, stops[3].y1, stops[3].stated_from, stops[3].date_how) == (1945, 1951, None, "place")


def test_every_sentence_of_a_history_stands_in_the_chain(g):
    notice = {**NOTICE, "fields": [{"label": "Historique", "value": "Acheté à Lemmers, Paris, en 1941.\nVendu à Schoeller.\nIl est à Munich en 1942."}]}
    stops = reader(g).notice(notice)
    assert [(s.status, s.place) for s in stops] == [("placed", "paris"), ("none", None), ("placed", "munich")]
    assert stops[1].words == "Vendu à Schoeller."


def test_a_sentence_about_a_restitution_decision_stays_out_and_still_breaks_the_chain(g):
    r = reader(g)
    notice = {**NOTICE, "fields": [{"label": "Historique", "value": "Déposé à Brest en 1960.\nLa Commission pour l'indemnisation des victimes de spoliations a recommandé la restitution le 6 septembre 2021.\nL'œuvre a été restituée le 7 février 2022 aux ayants droit de Paris, à Paris.\nElle est rapportée à Paris, au siège de la Commission de restitution, en juillet 1948."}]}
    stops = r.notice(notice)
    assert [(s.status, s.words is None, s.reason) for s in stops[1:3]] == [("none", True, "left out")] * 2
    assert not any("indemnisation" in (s.words or "") or "ayants" in (s.words or "") for s in stops)
    assert stops[3].place == "paris" and "Commission de restitution" in stops[3].words
    assert r.tally["left_out:restitution"] == 2


@pytest.mark.parametrize("sentence", [
    "Le Tribunal Judiciaire de Paris a rejeté la demande en 2021.",
    "La Cour de Cassation a confirmé cette décision.",
    "Le tableau est radié de l'inventaire spécial provisoire en 1999.",
    "Situation réglée en 2005 avec les ayants droit d'Alphonse Kann ;",
    "Le tableau est restitué le 17 mai 2005 aux héritiers d'Anna Jaffé.",
])
def test_these_sentences_are_left_out(g, sentence):
    stops = reader(g).notice({**NOTICE, "fields": [{"label": "Historique", "value": sentence}]})
    assert [(s.status, s.reason, s.words) for s in stops] == [("none", "left out", None)]


def test_a_sale_to_heirs_is_no_restitution(g):
    stops = reader(g).notice({**NOTICE, "fields": [{"label": "Historique", "value": "Il est présenté à la vente Lecomte à Paris en 1906, et adjugé 850 F aux héritiers."}]})
    assert [s.place for s in stops] == ["paris"]


def test_a_museum_step_about_a_restitution_is_left_out(g):
    r = reader(g)
    step = {"date": "2006", "year": 2006, "text": "restituted to the heirs, Paris, 2006, on the advice of the Restitutions Committee", "place": None}
    stops = r.museum({**MUSEUM, "chain": {"entries": [{"step": step}]}})
    assert (stops[0].status, stops[0].words, stops[0].reason) == ("none", None, "left out")
    assert r.tally["left_out:restitution"] == 1


def test_a_notice_field_this_file_does_not_name_is_never_read(g):
    stops = reader(g).notice(NOTICE)
    assert not any("Restitu" in (s.words or "") for s in stops)
    assert {s.field for s in stops} <= set(P.FIELDS_READ)


MUSEUM = {"id": "museum:cleveland:1", "kind": "museum", "title": "A Picture", "artist": "A", "source": {"name": "Cleveland Museum of Art", "ref": "2006.1"}, "reading": [], "numbers": [], "size": [], "compare": {},
          "fields": [{"label": "Acquired", "value": "2006"}],
          "chain": {"kind": "steps", "entries": [{"step": {"date": "by 1973", "year": 1973, "text": "Senator William Benton", "place": None}}, {"gap": {"from": 1973, "to": 1996, "years": 23}},
                                                 {"step": {"date": "by 1996", "year": 1996, "text": "Merrill C. Berman, New York, NY", "place": "New York"}},
                                                 {"step": {"date": "2002", "year": 2002, "text": "(D. Wigmore Fine Art, Inc., New York, NY)", "place": None}}]}}


def test_a_museum_gives_its_steps_and_where_it_is_now(g):
    museums = {**LIST, "places": [*LIST["places"], place("cma", "Cleveland Museum of Art", "US", "museum", museums=["Cleveland Museum of Art"])]}
    stops = reader(P.Gazetteer(museums)).museum(MUSEUM)
    assert [(s.status, s.how, s.place) for s in stops] == [("none", "field", None), ("placed", "field", "new-york"), ("placed", "text", "new-york"), ("placed", "field", "cma")]
    assert (stops[1].stated_from, stops[1].stated_to) == (None, 1996)    # "by 1996" says only when it had begun
    assert (stops[2].stated_from, stops[2].stated_to) == (2002, 2002)
    assert (stops[3].y0, stops[3].y1, stops[3].date_how) == (2006, P.NOW, "now")


def test_a_record_with_no_placed_stop_keeps_only_what_is_counted(g):
    bare = {**MUSEUM, "source": {"name": "Nowhere Museum", "ref": "1"}, "chain": {"entries": [{"step": {"date": None, "year": None, "text": "Someone", "place": None}}]}}
    stops, r = P.build([bare], g)
    assert [s.status for s in stops] == ["unresolved"]
    assert r.tally["museum:unresolved"] == 1


def records_db():
    db = sqlite3.connect(":memory:")
    db.execute("create table numbers(kind text, norm text, verbatim text, how text, record_id text, sentence text)")
    db.execute("create table records(id text, title text, kind text)")
    rows = [("mnr", "234", "MNR00234", "stated", "wikidata:Q1"), ("munich", "769", "769", "stated", "wikidata:Q1"), ("mnr", "234", "MNR 234", "stated", "notice:MNR00234"),
            ("munich", "1758", "1758", "extracted", "notice:MNR00234"), ("munich", "769", "769 Aussee 678", "stated", "card:1"), ("munich", "1758", "1758/Aussee 1557", "stated", "card:2"),
            ("munich", "769", "769", "link", "photo:Q1-769")]
    db.executemany("insert into numbers values(?,?,?,?,?,null)", rows)
    db.executemany("insert into records values(?,?,?)", [("card:1", "Portrait", "card"), ("card:2", "Landscape", "card")])
    return db


BODIES = {"wikidata:Q1": {"size": [[132.5, 104.0]], "artist": "Franz Xaver Winterhalter", "compare": {}}, "notice:MNR00234": {"size": [[131.0, 104.0]], "artist": "KRUGER Franz", "compare": {"former": ["Winterhalter"]}},
          "card:1": {"size": [[104.5, 132.0]], "artist": "Winterhalter, F X", "compare": {}}, "card:2": {"size": [[191.0, 130.0]], "artist": None, "compare": {}}}


def test_a_join_needs_a_stated_link_and_details_that_agree():
    joins = P.find_joins(records_db(), BODIES.__getitem__)
    assert [(a, b, kind) for a, b, kind, _ in joins] == [("notice:MNR00234", "card:1", "link")]
    assert "Wikidata item Q1 states MNR 234 and Munich number 769" in joins[0][3] and "size agrees" in joins[0][3]


def test_a_shared_number_alone_joins_nothing():
    """MNR 234 writes 1758, but card 1758 is a landscape of another size: a real case."""
    assert not any(b == "card:2" for _, b, _, _ in P.find_joins(records_db(), BODIES.__getitem__))


def test_a_photo_link_never_joins_records():
    assert not any("photo" in a + b for a, b, _, _ in P.find_joins(records_db(), BODIES.__getitem__))


def test_sizes_that_differ_refuse_a_join_whatever_the_name_says():
    one = {"size": [[100.0, 80.0]], "artist": "Monet", "compare": {}}
    other = {"size": [[50.0, 40.0]], "artist": "Monet, Claude", "compare": {}}
    assert P.agrees(one, other) is None


def test_a_name_joins_only_by_family_name():
    bare = {"size": [], "artist": None, "compare": {}}
    assert P.agrees({**bare, "artist": "KRUGER Franz (dit Pferde)"}, {**bare, "artist": "Krüger, Franz"}) == "the artist's family name agrees"
    assert P.agrees({**bare, "artist": "Franz Xaver Winterhalter"}, {**bare, "artist": "Winterhalter, F X"}) == "the artist's family name agrees"
    assert P.agrees({**bare, "artist": "Pietro Longhi"}, {**bare, "artist": "Pietro Rotari"}) is None
    assert P.agrees({**bare, "artist": "Anonyme"}, {**bare, "artist": "Anonyme"}) is None


def test_a_card_two_notices_both_claim_joins_neither():
    db = records_db()
    db.executemany("insert into numbers values(?,?,?,?,?,null)", [("mnr", "235", "MNR 235", "stated", "notice:MNR00235"), ("munich", "769", "769", "extracted", "notice:MNR00235")])
    bodies = {**BODIES, "notice:MNR00235": {"size": [[132.0, 105.0]], "artist": None, "compare": {}}}
    assert not [row for row in P.find_joins(db, bodies.__getitem__) if row[1] == "card:1"]


def test_twin_cards_are_marked_apart_from_links():
    db = records_db()
    db.executemany("insert into numbers values(?,?,?,?,?,null)", [("munich", "769", "769 Aussee 678", "stated", "card:3", )])
    db.execute("insert into records values('card:3', 'Portrait', 'card')")
    twins = [row for row in P.find_joins(db, {**BODIES, "card:3": BODIES["card:1"]}.__getitem__) if row[2] == "twin"]
    assert [(a, b) for a, b, _, _ in twins] == [("card:1", "card:3")]


def test_the_file_counts_what_it_could_not_place(tmp_path, g):
    stops, r = P.build([NOTICE, card()], g)
    counts = P.write(tmp_path / "places.sqlite", stops, g, [("a", "b", "link", "why")], r, generation="g")
    assert counts["statements"]["unresolved"] == 1 and counts["statements"]["broad"] == 1
    assert counts["places"] == len({s.place for s in stops if s.place})
    db = sqlite3.connect(tmp_path / "places.sqlite")
    assert db.execute("select written, reason, n from unresolved where status='unresolved'").fetchall() == [("musée de Linz", "a museum that was planned and never built, so it has no site", 1)]
    assert json.loads(db.execute("select value from meta where key='measured'").fetchone()[0]) == {"text": "x of 50"}
    assert db.execute("select count(*) from places where lat is null").fetchone() == (0,)
