"""Auction sales: every row counted, facts kept as written, and no seller or buyer field in the export."""
import collections
import json
import sqlite3
from pathlib import Path

import pytest
import yaml

from tests import _paths
from tests.test_records import world, write

from okg.substrate.concord.packs import extract, parse_pack  # noqa: E402
from provenance_sources import records as rec, sale_records as S  # noqa: E402
import export_places as P  # noqa: E402
import export_records as X  # noqa: E402


def sale(catalog="D-1", city="Munich", country="Germany", **more):
    return {"subtype": "sale_event", "key": catalog, "attrs": {
        "catalog_number": catalog, "city": city, "country": country, "auction_house_names": ["Haus Weinmüller"], "begin_date_year": "1938", "begin_date_month": "3", "begin_date_day": "9",
        "end_date_year": "1938", "end_date_month": "3", "end_date_day": "10", "title_page_sellers": ["Frau SELLERONE, Hauptstr. 7"], "notes": "aus dem Besitz SELLERTWO", **more}}


def lot(catalog="D-1", number="0001", key=None, **more):
    return {"subtype": "sale_lot", "key": key or f"{catalog}:{number}", "attrs": {
        "catalog_number": catalog, "lot_number": number, "title": "Bildnis einer Dame", "title_display": f"Lot {number}: Bildnis", "artist_names": ["[Unbekannt]"], "object_type": "Gemälde", "materials": "Öl auf Holz",
        "dimensions": "20 x 30 cm", "lot_date_year": "1938", "lot_date_month": "03", "lot_date_day": "09", "seller_names": ["Herr SELLERTHREE, Lindenweg 4"], "buyer_names": ["BUYERONE"],
        "transaction": "Verkauft", "price_1_amount_verbatim": "400", "price_1_currency": "Reichsmark", "start_price_amount_verbatim": "300", "start_price_currency": "Reichsmark", "estimate_amount_verbatim": "500", "estimate_currency": "Reichsmark", **more}}


def offer(key="D-1:0001"):
    return {"subtype": "provenance_event", "key": f"{key}:ev:1", "attrs": {"event_type": "auction_offer", "source_entry": key, "seller_names": ["Herr SELLERTHREE"]}}


ROWS = [sale(), sale("D-2", city="Amsterdam", country="Netherlands"), sale("D-3", city="Atlantis"), lot(), lot(number="0002", key="D-1:0002~3c2008ae"), lot(number="0002", key="D-1:0002~9ab12def"), offer(), offer("D-1:0002~3c2008ae"), offer("D-1:0002~9ab12def")]


def chunks(rows, size=7):
    body = "".join(json.dumps(r) + "\n" for r in rows).encode("utf-8")
    return [body[i:i + size] for i in range(0, len(body), size)]


def read(rows=ROWS):
    counts = collections.Counter()
    return list(S.read_sales(chunks(rows), counts)), counts


def docs():
    made, _ = read()
    out = []
    for kind, attrs in made:
        title = S.sale_title(attrs) if kind == S.SALE else attrs["title_display"]
        name = "sale" if kind == S.SALE else "lot"
        out.append({"doc_kind": kind, "title": title, "values": [{"key": name, "name": kind, "payload": attrs}]})
    return out


def built():
    out = X.Output()
    X.auction_records(out, docs())
    X.check_clean(out)
    return out


def values(record):
    return {f["label"]: f["value"] for f in record["fields"]}


def test_the_reader_counts_every_row_in_pieces_and_the_total_adds_up():
    made, counts = read()
    assert [k for k, _ in made].count(S.LOT) == 3 and [k for k, _ in made].count(S.SALE) == 3
    assert counts["sale_file_rows"] == len(ROWS) == counts["sale_lots_used"] + counts["sale_events_used"] + counts["sale_auction_offer_events_left_out"]
    assert (counts["sale_lots_used"], counts["sale_events_used"], counts["sale_auction_offer_events_left_out"]) == (3, 3, 3)
    assert counts["sales_without_lots"] == 2 and counts["sale_lots_repeated_key"] == 2


@pytest.mark.parametrize("rows, words", [
    ([{"subtype": "other", "key": "x", "attrs": {}}], "unknown kind"),
    ([lot()], "does not hold"),
    ([sale(), sale()], "sale appears twice"),
    ([sale(), lot(), lot()], "lot key appears twice"),
])
def test_a_file_that_is_not_as_expected_stops_the_read(rows, words):
    with pytest.raises(S.SalesError, match=words):
        read(rows)


def test_read_counts_account_for_the_sales_and_the_token_names_the_file(tmp_path):
    root, labels, units = world(tmp_path)
    write(root / "laptop" / "sources-mosaic" / "out" / "records" / "sales_d1930_1945.jsonl", ROWS)
    reading = rec.read_all(root, labels, units)
    summary = next(v for v in reading.versions if v.family == "read_summary").values[0].payload
    assert summary["sale_lots_used"] + summary["sale_events_used"] + summary["sale_auction_offer_events_left_out"] == summary["sale_file_rows"] == len(ROWS)
    assert rec.SALES_TABLE in reading.hashes
    sales = [v for v in reading.versions if v.entity.startswith("sale:")]
    assert collections.Counter(v.doc_kind for v in sales) == {"sale_lot": 3, "sale": 3}
    assert all(value.name in ("sale", "sale_lot") for v in sales for value in v.values)
    assert not {v.family for v in sales} & {"read_summary"} and len({(v.entity, v.version) for v in sales}) == 6


def test_sales_add_no_item_ownership_record_or_owner_name(tmp_path):
    root, labels, units = world(tmp_path)
    before = rec.read_all(root, labels, units)
    write(root / "laptop" / "sources-mosaic" / "out" / "records" / "sales_d1930_1945.jsonl", ROWS)
    after = rec.read_all(root, labels, units)
    assert [v for v in after.versions if not v.entity.startswith("sale:") and v.family != "read_summary"] == [v for v in before.versions if v.family != "read_summary"]
    pack = parse_pack(yaml.safe_load((_paths.ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8")))
    found = extract(pack, after.versions, {})
    assert not [i for i in found.items if i.entity.startswith("sale:")]


def test_a_sale_record_holds_what_the_catalogue_says():
    record = built().records["sale:D-1"]
    assert record["kind"] == "sale" and record["kind_label"] == "Auction sale, 1930 to 1945"
    assert record["title"] == "Haus Weinmüller, Munich, 1938-03-09, D-1"
    assert values(record) | {"Source": ""} == {"Auction house": "Haus Weinmüller", "City": "Munich", "Country": "Germany", "First day": "1938-03-09", "Last day": "1938-03-10", "Catalogue number": "D-1", "Lots in the Getty data": "3", "Source": ""}
    assert "Getty Research Institute" in values(record)["Source"] and "Modified" in values(record)["Source"]


def test_a_sale_with_no_lots_says_so():
    assert values(built().records["sale:D-2"])["Lots in the Getty data"] == "No lots in the Getty data"


def test_a_lot_record_keeps_its_facts_as_written_and_points_at_its_sale():
    record = built().records["sale_lot:D-1:0001"]
    assert record["artist"] == "[Unbekannt]" and record["title"] == "Bildnis einer Dame" and record["kind_label"] == "Auction lot, 1930 to 1945"
    field = values(record)
    assert field["Outcome as written"] == "Verkauft"
    assert (field["Hammer price"], field["Starting price"], field["Estimate"]) == ("400 Reichsmark", "300 Reichsmark", "500 Reichsmark")
    assert (field["Artist as written"], field["Size as stated"], field["Lot number"], field["Sale date"], field["Sale"]) == ("[Unbekannt]", "20 x 30 cm", "0001", "1938-03-09", "sale:D-1")
    assert field["Object type"] == "Gemälde" and field["Materials"] == "Öl auf Holz" and field["Title as written"] == "Bildnis einer Dame"


def test_a_currency_with_no_amount_is_no_price():
    assert X.price({"price_1_currency": "RM"}, "price_1_amount_verbatim", "price_1_currency") is None


def test_repeated_keys_stay_separate_records():
    assert {"sale_lot:D-1:0002~3c2008ae", "sale_lot:D-1:0002~9ab12def"} <= set(built().records)


def one_lot(**more):
    out = X.Output()
    X.auction_records(out, [{"doc_kind": S.LOT, "title": "t", "values": [{"key": "lot", "name": S.LOT, "payload": {**lot()["attrs"], "key": "D-1:0001", **more}}]}])
    return out.records["sale_lot:D-1:0001"]


def test_an_attribution_stands_beside_the_artist_and_is_searched():
    record = one_lot(artist_names=["Perugino"], attribution_qualifiers=["Kopie nach"])  # D-1708:0096
    assert values(record)["Artist as written"] == "Perugino" and values(record)["Attribution as stated"] == "Kopie nach"
    assert "Kopie nach" in record["text"]


def test_a_group_price_keeps_its_note():
    field = values(one_lot(price_1_note="für die Lose 121-207", estimate_note="für die Lose 774-781"))  # D-2446:0121
    assert (field["Price note"], field["Estimate note"]) == ("für die Lose 121-207", "für die Lose 774-781")


@pytest.mark.parametrize("outcome", ["Unverkauft", "Unverkauft [?]", "Verkauft [?]", "Zurückgezogen", "Unbekannt"])
def test_only_a_sold_lot_has_a_hammer_price(outcome):
    field = values(one_lot(transaction=outcome))
    assert field["Outcome as written"] == outcome and field["Price as stated"] == "400 Reichsmark" and "Hammer price" not in field


def test_a_sold_lot_has_a_hammer_price_and_no_price_as_stated():
    field = values(one_lot())
    assert field["Hammer price"] == "400 Reichsmark" and "Price as stated" not in field


def test_further_prices_and_a_title_note_are_kept():
    field = values(one_lot(price_2_amount_verbatim="5700", price_2_currency="Reichsmark", price_2_note="für die Lose 14[a-e]", price_3_amount_verbatim="55", title_modifier="DIESES LOS: Zeichnung"))
    assert (field["Second price as stated"], field["Second price note"], field["Third price as stated"], field["Title note"]) == ("5700 Reichsmark", "für die Lose 14[a-e]", "55", "DIESES LOS: Zeichnung")


def test_a_sale_that_ran_on_says_so_in_its_last_day():
    made, _ = read([sale(end_date_modifier="und folgende Tage")])
    out = X.Output()
    a = made[0][1]
    X.auction_records(out, [{"doc_kind": S.SALE, "title": S.sale_title(a), "values": [{"key": "sale", "name": S.SALE, "payload": a}]}])
    assert values(out.records["sale:D-1"])["Last day"] == "1938-03-10 und folgende Tage"


def test_columns_nothing_reads_are_not_kept():
    attrs = {"title": "t", "lot_notes": "n", "artist_info": "i", "hand_notes": ["h"], "normalised_by": ["x"], "artist_identity_keys": ["k"], "lot_earliest_end": "d", "lot_latest_start": "d", "seller_names": ["graph may hold"]}
    assert S.kept(attrs) == {"title": "t", "seller_names": ["graph may hold"]}


def test_getty_writes_the_hague_inverted_and_the_reviewed_list_places_it():
    g = P.Gazetteer(yaml.safe_load(P.GAZETTEER.read_text(encoding="utf-8")))
    hit = g.town("Hague, The")
    assert hit.status == "placed" and hit.place.id == "the-hague"
    assert g.town("Aachen").status == "unresolved"


def test_sellers_and_buyers_are_shown_without_addresses_and_titles_and_artists_stay_as_written(tmp_path):
    """Seller and buyer fields are shown with the address cut. A title or artist the catalogue wrote is not changed, even when it holds a name."""
    title = "ÖLSTUDIE aus dem Nachlaß A. Flamm: Italienische Küstenlandschaft"  # D-2351:0095
    named = one_lot(title=title, seller_names=["aus dem Nachlaß A. Flamm", "Frau Kommerzienrat Jandorf, Berlin W, Lützowplatz 13", "Freyung 1, 2. Stiege, 4. Stock, Tür 14, Telephon U 29-3-35"], artist_names=["Lesser Ury"])
    assert named["title"] == title and values(named)["Title as written"] == title and named["artist"] == "Lesser Ury"
    assert [f["value"] for f in named["fields"] if f["label"] == "Seller as stated"] == ["aus dem Nachlaß A. Flamm", "Frau Kommerzienrat Jandorf, Berlin"]
    assert "seller_names" not in json.dumps(named, ensure_ascii=False)
    out = built()
    path = tmp_path / "records.sqlite"
    X.write(out, path, generation="g", code=None, counts={}, finding_rows=[])
    db = sqlite3.connect(path)
    body = " ".join(r[0] for r in db.execute("select body from records"))
    search = " ".join(" ".join(map(str, r)) for r in db.execute("select record_id, title, people, numbers, text from search"))
    assert dict(db.execute("select key, value from meta"))["sale_note"] == X.SALE_NOTE
    for text in (body, search):
        assert "Herr SELLERTHREE" in text and "BUYERONE" in text
        for word in ("Lindenweg", "SELLERONE", "SELLERTWO", "Hauptstr", "seller_names", "buyer_names", "title_page_sellers"):
            assert word not in text


@pytest.mark.parametrize("written, shown", [
    ("Wien, I., Kärntnerring 4, I. Stock, Telephon U-46-0-48", "Wien"),
    ("Frau Kommerzienrat Jandorf, Berlin W, Lützowplatz 13", "Frau Kommerzienrat Jandorf, Berlin"),
    ("Wien, VI., Mariahilfer Straße 105. I. Stiege, II. Stock, Tür 16. Tel. B-29-3-27", "Wien"),
    ("ein Wiener Industrieller, Wien I., Schauflergasse 2, III. Stock, Tür 8, Telephon U-28-2-13", "ein Wiener Industrieller, Wien"),
    ("Familienbesitz eines Großindustriellen, Wien, I., Reichsratsstraße 17, Mezzanin - Telephon Nr. A-24-0-44", "Familienbesitz eines Großindustriellen, Wien"),
    ("Baden bei Wien, Christallniggasse 7. Telephon: Fernamt Baden 931/6", "Baden bei Wien"),
    ("Wien, IV., Tilgnerstraße 5 (Ecke Brahmsplatz) II. Stock / Telephon U-41-0-65 [Felix Bellak]", "Wien, [Felix Bellak]"),
    ("Wien IX, Hermann-Göring-Platz 10, Parterre links, Fernruf A 28-4-91", "Wien"),
    ("Kammersänger Richard Mayr, Wien, IV., Paniglgasse 16, Mezz., Tür 2, Telephon U-46-1-20", "Kammersänger Richard Mayr, Wien"),
    ("Wiener Großindustrieller, Wien, IV., Prinz Eugen-Straße 34, III. Stock, Tür 5", "Wiener Großindustrieller, Wien"),
    ("Hofrat Dr. Ing. e. h. Alexander Koch, Darmstadt, Annastraße 25", "Hofrat Dr. Ing. e. h. Alexander Koch, Darmstadt"),
    ("Dr. S. (Berlin W 15, Kaiserallee 208)", "Dr. S. (Berlin)"),
    ("Wien, I., Weihburggasse 32 (Parkring 14), Telephon Nr. R-21-202", "Wien"),
    ("aus dem Nachlasse des Herrn Ing. Adalbert Szanditz, Stadtbaumeister, Wien VIII, Neudeggergasse 1 u. 3", "aus dem Nachlasse des Herrn Ing. Adalbert Szanditz, Stadtbaumeister, Wien"),
    ("Wien, XIX., Hohe Warte 46 (Haltestelle Straßenbahn G2) Telephon B-13-8-29", "Wien"),
    ("Wohnungseinrichtung der Villa Jasminweg 4 (Westend, Berlin)", "Wohnungseinrichtung der Villa (Westend, Berlin)"),
    ("Herr Paul (von) Sonnenthal in Wien, XVIII./1, Haizingergasse 29, Hochparterre", "Herr Paul (von) Sonnenthal in Wien"),
    ("Richter, Franz Josefstr. 30/II", "Richter"),
    ("K., Berlin W 35, Von der Heydtstraße 6", "K., Berlin"),
    ("Mödling bei Wien, Dr. Ludwig-Rieger-Straße 28. Telephon 240", "Mödling bei Wien"),
    ("Herr H. v. B., Geheimer Oberregierungsrat und Gesandter a. D., Tiergartenstrasse 34a, ptr., Berlin", "Herr H. v. B., Geheimer Oberregierungsrat und Gesandter a. D., Berlin"),
    ("Wohnung Wien IV., Prinz Eugenstraße 62, Eingang Goldeggasse 2, Mezzanin, Tür 15", "Wohnung Wien"),
    ("Schrudler, Hofgartenstr 1[ ?]", "Schrudler"),
    ("R. Rutgers, Nußbaumstr. [?] 12", "R. Rutgers"),
    ("[...] Curt Uhle, Chemnitz Weststr. ii", "[...] Curt Uhle, Chemnitz"),
    ("Freyung 1, 2. Stiege, 4. Stock, Tür 14, Telephon U 29-3-35", None),
])
def test_an_address_or_telephone_is_cut_and_the_name_and_city_stay(written, shown):
    assert S.without_address(written) == shown


@pytest.mark.parametrize("written", [
    "aus Privatbesitz", "Besitz J (25): Besitz Ehlers - Göttingen", "Besitz JG (140): Partie aus der Sammlung Prinz Johann Georg. Die Blätter tragen den Stempel JG mit der Krone.",
    "Besitz A (62)", "Besitz B1 (128)", "private Kunstsammlung (Versteigerung zufolge Zahl 27 H c 356/35/17 des Exekutionsgerichtes Wien)", "[52] Schniewind, Neviges", "101.) D. S., Wien", "134. [Deckname] Isolde",
    "1864 Ct. Sergei Stroganoff (2).", "22039 RSJ", "B 244.", "-12", "(16) M. in Dresden", "Mayring", "Meyring", "Kufer", "Ufer", "Str.", "Str. i. S.", "Frau Str.-R.", "Sammlung Vieweg (Braunschweig)", "Sammlung Baron v. Bethmann-Hollweg, Burg Rheinbeck",
    "Pfeufer", "Dr. Graff, Herford 4 W", "Sammlung Vieweg 12", "Galerie Ring 5", "Galerie am Ring 5", "Sammlung Göring 4", "Tel Aviv 12",
])
def test_a_name_that_looks_like_an_address_stays_word_for_word(written):
    assert S.without_address(written) == written


def test_each_sale_gets_one_stop_lots_get_none_and_an_off_list_city_is_counted():
    records = list(built().records.values())
    records = [json.loads(json.dumps(r)) for r in records]
    g = P.Gazetteer({"places": [{"id": "munich", "name": "Munich", "lat": 48.0, "lon": 11.0, "country": "DE", "kind": "town"}, {"id": "amsterdam", "name": "Amsterdam", "lat": 52.0, "lon": 4.0, "country": "NL", "kind": "town"}]})
    stops, reader = P.build(records, g)
    assert {s.record for s in stops} == {"sale:D-1", "sale:D-2", "sale:D-3"} and len(stops) == 3 and all(s.layer == "sale" for s in stops)
    munich = next(s for s in stops if s.record == "sale:D-1")
    assert (munich.status, munich.place, munich.y0, munich.y1, munich.date_how, munich.date_words) == ("placed", "munich", 1938, 1938, "stated", "1938-03-09 to 1938-03-10")
    assert reader.tally["sale:placed"] == 2 and reader.tally["sale:unresolved"] == 1
    assert ("Atlantis", "sale", "unresolved", "not on the list") in reader.unresolved
    assert "sale" in P.LAYERS and "1930 to 1945" in P.LAYERS["sale"]


def test_a_date_with_a_zero_month_or_day_shows_only_what_is_stated():  # D-632, D-3333
    assert S.date_text("1932", "0", "0") == "1932" and S.date_text("1934", "00", "00") == "1934"
    assert S.date_text("1932", "5", "0") == "1932-05" and S.date_text("1932", "0", "7") == "1932"
    assert S.first_day({"begin_date_year": "1932", "begin_date_month": "0", "begin_date_day": "0"}) == "1932"
    assert S.date_text("1935", "01", "31") == "1935-01-31" and S.date_text("0", "1", "1") is None


def test_the_checks_of_a_record_come_out_in_one_order_whatever_order_they_went_in():  # card:167393381
    a = {"check": "loss-list-match", "name": "n", "outcome": "no_finding", "reason": "one", "finding": None, "on": None}
    b = {**a, "reason": "two", "on": "card:1"}
    name = a["check"]
    if name not in (*X.F.CHECKS, *X.F.RECORD_ONLY):
        name = next(iter(X.F.CHECKS))
    a["check"] = b["check"] = name
    forward, backward = [a, b], [b, a]
    X.sort_checks(forward)
    X.sort_checks(backward)
    assert forward == backward
