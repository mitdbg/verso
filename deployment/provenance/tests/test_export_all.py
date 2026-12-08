"""The streamed kinds of records.sqlite: the held text sources, the museums' open data and the wikidata
source. Each fixture document becomes one record with the fields it states and no others; each source
is shown as its terms allow (open, reference only, or withheld); nothing is dropped without a count; and
the kinds written before are byte for byte as they were."""
import collections
import json
import sqlite3
from urllib.parse import quote, unquote

import pytest

from tests import _paths  # noqa: F401
import tests.test_export_records as E
import export_findings as F
import export_records as X

GEN = E.GEN
SECRET = "Woorden van het advies die niet gepubliceerd mogen worden"
BOARD_TEXT = "Der Beirat empfiehlt die Rückgabe"


def doc(kind, entity, family, title, values, text=None):
    blocks = [{"key": "title", "kind": "title", "text": title, "payload": {}}]
    if text is not None:
        blocks.append({"key": "p1", "kind": "page", "text": text, "payload": {"page": "1"}})
    return {"doc_kind": kind, "entity": entity, "family": family, "version": family, "title": title, "blocks": blocks,
            "values": [{"key": key, "name": name, "payload": payload} for key, name, payload in values]}


def one(docs, existing=(), tally=None):
    tally = tally or X.StreamTally()
    records = list(X.stream_records(docs, set(existing), tally, every=True))
    return records, tally


def pairs(record):
    return [(f["label"], f["value"]) for f in record["fields"]]


def searchable(record):
    return json.dumps([record["text"], record["people"], record["title"]], ensure_ascii=False)


UK = doc("uk_panel_report", "uk_sap:123", "report", "123_report: Report of the Panel", [("document", "source_document", {
    "source": "uk_sap", "file": "records/uk_sap/text/123_report.txt", "pdf_sha256": "ab", "url": "https://www.gov.uk/x.pdf", "text_chars": "20",
    "pages": "1", "licence_note": "Open Government Licence v3.0", "terms_care": "official report"})], text="The Panel recommends the return of NK 1759.")
AT_EN = doc("at_board_decision", "at_beirat:Kann_2010", "en", "Kann_2010_englisch: Decision", [("document", "source_document", {
    "source": "at_beirat", "file": "records/at_beirat/text/Kann_2010_englisch.txt", "url": "https://provenienzforschung.gv.at/x.pdf", "pages": "1",
    "language": "en", "licence_note": "Public decision"})], text=BOARD_TEXT)
AT_DE = doc("at_board_decision", "at_beirat:Kann_2010", "de", "Kann_2010: Beschluss", [("document", "source_document", {
    "source": "at_beirat", "file": "records/at_beirat/text/Kann_2010.txt", "url": "https://provenienzforschung.gv.at/y.pdf", "pages": "1",
    "language": "de", "licence_note": "x"})], text=BOARD_TEXT)
BUEHRLE = doc("buehrle_report", "buehrle:report_2024", "report", "report_2024: " + BOARD_TEXT, [("document", "source_document", {
    "source": "buehrle", "file": "records/buehrle/text/report_2024.txt", "url": "https://example.org/b.pdf", "pages": "1", "licence_note": "x"})], text=BOARD_TEXT)
NL = doc("nl_committee_advice", "nl_rc:/adviezen/x/", "nl", "Advies X", [("document", "source_document", {
    "source": "nl_rc", "file": "records/nl_rc/html/x.html.gz", "url": "https://www.restitutiecommissie.nl/adviezen/x/", "title_verbatim": "Advies X",
    "summary_verbatim": SECRET, "licence_note": "no reuse"})], text=SECRET)
NEPIP = doc("nepip_row", "nepip:Ackland Art Museum|2001.13.1", "row:2", "Ackland Art Museum: Jug", [("row", "nepip_object", {"title": "Jug", "description": SECRET})], text=SECRET)
DE = doc("de_commission_recommendation", "de_bk:1", "recommendation", "1: Empfehlung", [("document", "source_document", {"source": "de_bk", "file": "f", "licence_note": "x"})], text=SECRET)
RU = doc("ru_lostart_object", "ru_lostart:object:123/4", "object", "Портрет", [("object", "lost_object_entry", {
    "source": "ru_lostart", "card_id": "123/4", "card_link_verbatim": "/bitrix/urlrewrite.php123/4/", "page_entity": "ru_lostart:page:p1",
    "page_url": "https://www.lostart.ru/ru/razdel/", "position_on_page": "1", "control_number": "10", "inventory_number": "Ж-1",
    "fields_verbatim": json.dumps({"Заглавие / Наименование": "Портрет", "Инвентарный (учетный) номер": "Ж-1", "Контрольный номер": "10",
                                   "Описание": "Утрачен в 1941 году из собрания"}, ensure_ascii=False, sort_keys=True),
    "licence_note": "No licence stated"})], text="Портрет Ж-1 Утрачен в 1941 году из собрания")
SNK = doc("na_snk_unit", "na_snk:I/1", "unit", "1 Stukken betreffende de commissie,", [("unit", "archive_unit", {
    "source": "na_snk", "path": "I/1", "level": "file", "unit_number": "1", "title_verbatim": "Stukken betreffende de commissie,", "date_verbatim": "1944-1945",
    "handle": "http://hdl.handle.net/10648/a", "parent": "I", "url": "http://hdl.handle.net/10648/a", "licence_note": "CC0 (Nationaal Archief)"})], text="Zie de inleiding")
SNK_INVENTORY = doc("na_snk_inventory", "na_snk:inventory", "inventory", "Archief SNK", [("document", "source_document", {
    "source": "na_snk", "file": "records/na_snk/2.08.42.xml", "url": "https://www.nationaalarchief.nl/x", "licence_note": "x"})], text="Inleiding")
DESCRIPTION = doc("getty_sale_description", "getty-sale:D-A50", "description", "Lepke, Berlin, 1935, D-A50", [("description", "sale_description", {
    "catalog_number": "D-A50", "sale_code": "1935/05/07LEPKE", "sale_begin_year": "1935", "sale_begin_month": "5", "sale_begin_day": "7", "sale_end_year": "1935",
    "sale_end_month": "5", "sale_end_day": "8", "lugt_number_1": "12345", "title_pg_sell_1": "Sammlung Dr. X, Berlin W 15, Kaiserallee 208",
    "auc_copy_seller_1": "Dr. X", "sell_auth_name_1": "X, Dr.", "auc_house_name_1": "Rudolph Lepke", "auc_house_name_2": "Lepke, Potsdamer Str. 122a",
    "auc_house_auth_1": "Lepke (Rudolph)", "expert_1": "Hans Expert, Tel. 12 34", "comm_pr_1": "Maître Y", "sale_location": "Kunstauktionshaus",
    "city_of_sale": "Berlin", "country_auth": "Germany", "specific_loc": "Potsdamer Str. 122a", "no_of_ptgs_lots": "210", "notes": "Seller's notes kept in the graph only",
    "portal_url_1": "https://doi.org/10.11588/diglit.1", "source": "getty_sales_descriptions", "file": "records/getty/raw/sales_descriptions.csv",
    "url": "https://doi.org/10.11588/diglit.1", "licence_note": "CC0 1.0 (sales_catalogs.README.md)"})], text="Seller's notes kept in the graph only")


def museum(kind, entity, title, payload, terms="CC0"):
    return doc(kind, entity, "record", title, [("record", kind, {"record_id": entity.split(":", 1)[1], "source_file": "f", "terms_note": terms, **payload})])


NGA = museum("nga_object", "nga:0", "Saint James Major", {"objectid": "0", "accessionnum": "1937.1.2.c", "title": "Saint James Major", "attribution": "Grifo di Tancredi",
                                                         "provenancetext": "By 1808 Artaud de Montor", "wikidataid": "Q1", "uuid": "not shown",
                                                         "constituents": json.dumps([{"role": "previous owner", "constituent": {"preferreddisplayname": "Mellon Trust"}},
                                                                                     {"constituent": {"preferreddisplayname": "No Role"}}])})
MOMA_UNTITLED = museum("moma_artwork", "moma:3", "3", {"ObjectID": "3", "Artist": "Christian de Portzamparc"})
SMITHSONIAN_SILENT = museum("smithsonian_record", "smithsonian:npg_1", "Portrait", {
    "unit": "npg", "title": "Portrait", "record_link": "http://n2t.net/npg_1",
    "provenance_verbatim": "Owned by Jane Roe", "content": json.dumps({"freetext": {
        "name": [{"label": "Artist", "content": "John Painter"}, {"label": "Sitter", "content": "Jane Sitter"}], "date": [{"label": "Date", "content": "1901"}],
        "identifier": [{"label": "Object number", "content": "NPG.1"}, {"label": "Former number", "content": "X.9"}],
        "notes": [{"label": "Provenance", "content": "Owned by Jane Roe"}]}})})
SMITHSONIAN_RESTRICTED = museum("smithsonian_record", "smithsonian:npg_2", "Portrait two", {
    "unit": "npg", "title": "Portrait two", "record_link": "http://n2t.net/npg_2", "metadata_usage": json.dumps({"access": "Usage conditions apply"}),
    "content": json.dumps({"freetext": {"name": [{"label": "Artist", "content": "John Painter"}]}})})
NGA_ADDRESS = museum("nga_object", "nga:5", "Interior", {"objectid": "5", "accessionnum": "1950.1.1", "title": "Interior",
                                                       "provenancetext": "Sold to Agnew, Old Bond Street, London; bought by the museum"})
# The attributes of G-40013 as the parser wrote them in goupil.jsonl (the reader drops identity keys, earliest and
# latest dates and normalised_by), with G-433's title_editorial flag added. Its buyer's name and the addresses are made up,
# in the same shape as the real ones, so that no person's address is in the repository.
GOUPIL = doc("goupil_stock_entry", "goupil:G-40013", "goupil-stock-book", "Goupil 27564f: Lancret, Dessous de porte Cliché n° 459-495", [("record", "goupil_stock_entry", {
    "artist_authority_names": ["LANCRET, NICOLAS"], "artist_names": ["Lancret"], "artist_nationalities": ["French"], "artist_star_record_numbers": ["640"],
    "artist_ulan_ids": ["500029432"], "buyer_names": ["M. Dorval, 17 Faubourg Lambert"], "cost_amount": 150000.0, "cost_amount_verbatim": "150000",
    "cost_code": "PANNXZ", "dealer": "Goupil & Cie", "dimensions": "Toile seule 36 X 104#50 X 112", "dimensions_basis": "unit not stated; not converted",
    "entry_date_day": "20", "entry_date_month": "3", "entry_date_qualifier": "exact", "entry_date_year": "1902", "genre": "Genre", "goupil_event_order": "1",
    "goupil_object_id": "g-object-20823", "object_type": "Peinture", "page_image_url": "http://hdl.handle.net/10020/900239_FL1684455", "page_number": "78",
    "pi_record_no": "G-40013", "price_1_amount": 25000.0, "price_1_amount_verbatim": "25000", "price_1_code": "RANXZ", "price_1_currency": "francs",
    "price_1_note": "for numbers 27564a - 27564h", "row_number": "11", "sale_date_day": "9", "sale_date_month": "7", "sale_date_qualifier": "exact",
    "sale_date_year": "1902", "seller_authority_locations": ["5 rue Pavert", "48 rue de la Vigne"], "seller_modifiers": ["for", "through"],
    "seller_names": ["Chezelles", "Schorstein"], "source": "getty_pi_goupil", "stock_book_no": "15", "stock_number": "27564f", "stock_references": ["15:27564f:78:11"],
    "title": "Dessous de porte Cliché n° 459-495", "title_display": "Goupil 27564f: Lancret, Dessous de porte Cliché n° 459-495", "transaction": "Vendu",
    "verbatim_notes": "93 31/07/1908[?] [illi] primitivement Hotel de M. Vallet et Rousseau, Place Clermont, à Paris", "title_editorial": True,
    "key": "G-40013", "url": "http://hdl.handle.net/10020/900239_FL1684455", "terms": "CC0"})])
# G-38770 as the parser wrote it: a title with a street word, a joint owner's share and notes with dates, all shown.
GOUPIL_SHARE = doc("goupil_stock_entry", "goupil:G-38770", "goupil-stock-book", "x", [("record", "goupil_stock_entry", {
    "buyer_authority_locations": ["Londres"], "buyer_authority_names": ["William Marchant & Co."], "buyer_names": ["Marchant & Co"],
    "editor_notes": "William Marchant a été le successeur de Goupil Londres en 1901 (source Tate Gallery website).", "joint_owner_modifiers": ["1/2"],
    "joint_owner_names": ["Glaenzer"], "pi_record_no": "G-38770", "seller_names": ["Montaignac"], "title": "Boulevard pereire Hiver",
    "verbatim_notes": "Fo 241 31/07/1901 Compte à 1/2 avec Glaenzer & Chatain", "key": "G-38770", "terms": "CC0"})])
ERR = doc("err_card", "err-card:102", "err-card-page", "Frau mit Ziege", [("record", "err_card", {
    "card_id": "102", "url": "https://www.errproject.org/jeudepaume/card_view.php?CardId=102", "title": "Frau mit Ziege", "artist": "Courbet",
    "inventory_number": "Ka 1", "munich_no": "403/2", "owners": ["Alphonse Kann — St-Germain-en-Laye, France"], "transfers": [{"place": "Lager Peter", "date": "1941-02-01"}],
    "provenance_comments": "Beschlagnahmt bei Kann", "description": "Eine Frau", "terms": "silent", "disclaimer": "The Claims Conference ... (DISCLAIMER.txt)"})])
YALE = museum("yale_object", "yale:a1", "The Entombment", {"label": "The Entombment", "object_url": "https://lux.collections.yale.edu/data/object/a1",
                                                          "names": json.dumps([{"type": "Identifier", "classified_as": ["Accession Number"], "content": "1961.18.1"}]),
                                                          "statements": json.dumps([{"classified_as": ["Provenance"], "content": "Ex coll. A, Madrid"}]),
                                                          "makers": json.dumps([{"role": ["Artist"], "carried_out_by": ["Unknown, Spanish"], "statement": []}]),
                                                          "current_owner": json.dumps(["Yale University Art Gallery"]), "provenance_verbatim": "Ex coll. A, Madrid",
                                                          "pages": json.dumps(["https://artgallery.yale.edu/collections/objects/63807"])})
# Catalogue records copied from err_albums_mmf.jsonl (7372996) and err_albums_rg_238.jsonl (118739658), cut to the
# fields the export reads; the second is a Stroop Report photograph of USA Exhibit 275, not an album.
ERR_ALBUM_RECORD = {
    "levelOfDescription": "item", "title": "Lajoue: \"Die Botanik\" -  MA-B 116", "useRestriction": {"status": "Unrestricted"},
    "variantControlNumbers": [{"number": "Hitler Albums - Monuments Men", "type": "Search Identifier"}, {"number": "HD1-145417150", "type": "HMS/MLR Entry Number"}],
    "digitalObjects": [{"objectFilename": "HD1-145417150-001.jpg"}, {"objectFilename": "HD1-145417150-002.JPG"}],
    "ancestors": [{"distance": 3, "levelOfDescription": "collection", "title": "Monuments Men Foundation for the Preservation Art Collection", "naId": 4687913},
                  {"distance": 2, "levelOfDescription": "series", "title": "Photographic Albums", "naId": 4696837, "creators": [
                      {"creatorType": "Most Recent", "heading": "Einsatzstab Reichsleiter Rosenberg für die Besetzten Gebiete. (07/17/1940 - 1945)"}]},
                  {"distance": 1, "levelOfDescription": "fileUnit", "title": "Einsatzstab Reichsleiter Rosenberg (ERR) Photograph Album Number Seven", "naId": 7349309}],
    "naId": 7372996}
STROOP_RECORD = {
    "levelOfDescription": "item", "title": "Die Banditen entziehen sich der Festnahme durch Absprung. [These bandits are avoiding arrest by jumping down.]",
    "useRestriction": {"status": "Unrestricted"}, "scopeAndContentNote": "This item is a photo depicting a Jewish man in mid-fall after jumping from a burning building.",
    "generalNotes": ["\"Banditen\" (bandits) was a National Socialist buzzword used to refer to any type of Anti-Nazi resistance fighter."],
    "ancestors": [{"distance": 3, "levelOfDescription": "recordGroup", "naId": 565, "recordGroupNumber": 238, "title": "National Archives Collection of World War II War Crimes Records"},
                  {"distance": 2, "levelOfDescription": "series", "naId": 6102180, "title": "United States Exhibits", "creators": [
                      {"heading": "Office of the U.S. Chief of Counsel for the Prosecution of Axis Criminality. (05/02/1945 - 10/24/1946)"}]},
                  {"distance": 1, "levelOfDescription": "fileUnit", "naId": 596657, "title": "USA Exhibit 275"}],
    "naId": 118739658}


def album_doc(record, family="err_albums_mmf"):
    na_id = str(record["naId"])
    return doc("nara_err_album", f"nara-err-album:{na_id}", f"{family}:{na_id}", record["title"], [("record", "nara_err_album", {
        "na_id": na_id, "url": f"https://catalog.archives.gov/id/{na_id}", "title": record["title"], "level": record["levelOfDescription"],
        "use_restriction": record["useRestriction"]["status"], "digital_objects": len(record.get("digitalObjects") or []),
        "record_verbatim": json.dumps(record, sort_keys=True, ensure_ascii=False), "terms": "US National Archives catalogue record"})])


ALBUM = album_doc(ERR_ALBUM_RECORD)
ALBUM_AGAIN = {**ALBUM, "family": "err_albums_mmf:7372996:abcdef123456", "version": "err_albums_mmf:7372996:abcdef123456"}
STROOP = album_doc(STROOP_RECORD, "err_albums_rg_238")
ENTRY = doc("wd_item_fields", "wikidata-item:Q6", "wd-item-fields", "Landschaft mit Tobias", [("record", "wd_item_fields", {
    "qid": "Q6", "url": "https://www.wikidata.org/wiki/Q6", "rows": 2, "label_values": ["Landschaft mit Tobias", "Landscape with Tobias"],
    "inventory_values": ["2007.223.32"], "collection_values": ["Q160236"], "terms": "unchecked"})])
REGISTRY = doc("wd_registry_id", "wikidata-item:Q20", "wd-registry:lostart:542126", "Q20 lostart 542126", [("record", "wd_registry_id", {
    "qid": "Q20", "url": "https://www.wikidata.org/wiki/Q20", "registry": "lostart", "registry_id": "542126", "images": [], "terms": "unchecked"})])
ALL = [UK, AT_EN, AT_DE, BUEHRLE, RU, SNK, SNK_INVENTORY, DESCRIPTION, NGA, MOMA_UNTITLED, SMITHSONIAN_SILENT, GOUPIL, ERR, YALE, ALBUM, ENTRY, REGISTRY]


def test_the_terms_are_one_table_keyed_on_the_source():
    assert X.TERMS["uk_sap"][0] == X.OPEN and X.TERMS["at_beirat"][0] == X.REFERENCE and X.TERMS["nepip"][0] == X.WITHHELD
    for kind in X.STREAMED:
        assert kind in X.DOC_SOURCE
    assert {X.DOC_SOURCE[k] for k in ("uk_panel_report", "at_board_decision", "buehrle_report", "ru_lostart_object", "err_card", "yale_object")} <= set(X.TERMS)


def test_an_open_ruling_keeps_its_text_its_address_and_its_attribution():
    (record,), tally = one([UK])
    assert record["id"] == "uk_sap:123" and record["kind"] == "ruling" and record["title"] == "123_report: Report of the Panel"
    assert record["source"] == {"name": "UK Spoliation Advisory Panel", "ref": "123_report", "url": "https://www.gov.uk/x.pdf",
                                "licence": X.TERMS["uk_sap"][1], "credit": X.UK_ATTRIBUTION}
    assert pairs(record) == [("Title", X.UNTITLED), ("File", "123_report"), ("Pages", "1"), ("Text as held", "The Panel recommends the return of NK 1759."), ("Attribution", X.UK_ATTRIBUTION)]
    assert record["numbers"] == [] and record["text"] == "The Panel recommends the return of NK 1759." and tally.written["ruling"] == 1


@pytest.mark.parametrize("held", [AT_EN, AT_DE, BUEHRLE])
def test_a_board_decision_or_buehrle_report_is_a_reference_only(held):
    (record,), _ = one([held])
    body = json.dumps(record, ensure_ascii=False)
    assert BOARD_TEXT not in body and record["text"] == "" and record["source"]["note"] == X.REFERENCE_NOTE
    assert [label for label, _ in pairs(record)] == ["Title", "File"] and record["source"]["url"].startswith("https://")
    assert record["title"].endswith(f"file {held['values'][0]['payload']['file'].rsplit('/', 1)[-1][:-4]}")


def test_the_english_decision_is_its_own_record_beside_the_german():
    records, _ = one([AT_DE, AT_EN])
    assert [r["id"] for r in records] == ["at_beirat:Kann_2010", "at_beirat:Kann_2010~en"]


def test_a_document_under_a_reuse_limit_writes_nothing(tmp_path):
    records, tally = one([NL, NEPIP, DE, UK])
    assert [r["id"] for r in records] == ["uk_sap:123"]
    assert {d for d, _ in tally.left} == {"nl_committee_advice", "nepip_row", "de_commission_recommendation"}
    out, summary, rows, _folder = built(tmp_path)
    path = tmp_path / "records.sqlite"
    tally = X.StreamTally()
    X.write(out, path, generation=GEN, code="abc", counts=summary, finding_rows=rows,
            streamed_records=X.held_documents([NL, NEPIP, DE, UK], set(), tally), tally=tally)
    db = sqlite3.connect(path)
    everything = json.dumps([list(r) for t in ("records", "numbers", "search", "meta") for r in db.execute(f"select * from {t}")], ensure_ascii=False)
    assert SECRET not in everything and "restitutiecommissie" not in everything and "Ackland" not in everything
    left = {e["doc_kind"]: e for e in json.loads(dict(db.execute("select key, value from meta"))["counts"])["streamed"]["left_out"]}
    assert left["nl_committee_advice"]["count"] == 1 and "reuse limit" in left["nl_committee_advice"]["reason"]


def test_a_source_with_no_terms_is_withheld_and_counted(monkeypatch):
    monkeypatch.delitem(X.TERMS, "na_snk")
    records, tally = one([SNK])
    assert records == [] and tally.left[("na_snk_unit", f"{X.NO_TERMS}: na_snk")] == 1


def test_a_lost_object_is_a_reference_only_without_its_description():
    (record,), _ = one([RU])
    assert record["id"] == "ru_lostart:object:123%2F4" and record["kind"] == "lost_object" and record["title"] == "Портрет"
    assert pairs(record) == [("Заглавие / Наименование", "Портрет"), ("Инвентарный (учетный) номер", "Ж-1"), ("Контрольный номер", "10"), ("Card", "123/4")]
    assert "Утрачен" not in json.dumps(record, ensure_ascii=False) and record["text"] == ""
    assert record["source"]["url"] == "https://www.lostart.ru/ru/razdel/" and record["source"]["note"] == X.REFERENCE_NOTE
    assert [(n["kind"], n["verbatim"], n["how"]) for n in record["numbers"]] == [("inventory", "Ж-1", "stated")]


def test_an_archive_unit_keeps_its_date_as_written_and_the_inventory_its_own_id():
    unit, inventory = one([SNK, SNK_INVENTORY])[0]
    assert unit["kind"] == "archive_unit" and unit["id"] == "na_snk:I%2F1"
    assert pairs(unit) == [("Unit number", "1"), ("Title as written", "Stukken betreffende de commissie,"), ("Date as written", "1944-1945"),
                           ("Handle", "http://hdl.handle.net/10648/a"), ("Level", "file"), ("Part of", "I")]
    assert unit["compare"]["date"] == ["1944-1945"] and inventory["source"]["ref"] == "na_snk:inventory"


def test_a_sale_description_prints_its_date_columns_and_leaves_out_sellers_contacts_and_addresses():
    (record,), tally = one([DESCRIPTION], existing={"sale:D-A50"})
    body = json.dumps(record, ensure_ascii=False)
    assert record["kind"] == "sale_catalogue" and record["id"] == "getty-sale:D-A50" and record["title"] == "Getty sale catalogue D-A50"
    for word in ("Dr. X", "Kaiserallee", "Seller's notes", "Potsdamer", "Lepke (Rudolph)", "Hans Expert", "Maître Y", "Kunstauktionshaus", "1935-05-07"):
        assert word not in body
    assert pairs(record) == [("Title", X.UNTITLED), ("Catalog number", "D-A50"), ("Sale code", "1935/05/07LEPKE"), ("Lugt number 1", "12345"), ("Sale begin year", "1935"),
                             ("Sale begin month", "5"), ("Sale begin day", "7"), ("Sale end year", "1935"), ("Sale end month", "5"), ("Sale end day", "8"),
                             ("Link", "https://doi.org/10.11588/diglit.1"), ("Auc house name 1", "Rudolph Lepke"), ("Auc house name 2", X.WITHHELD_VALUE), ("City of sale", "Berlin"),
                             ("Country auth", "Germany"), ("No of ptgs lots", "210"), ("Auction sale record", "sale:D-A50"), ("Source", X.DESCRIPTION_CREDIT)]
    assert tally.values[("sale_catalogue", "auc_house_name_2", X.ADDRESS_REASON)] == 1
    assert {c for (_k, c, r) in tally.values if r == X.CONTACT_REASON} == {"expert_1", "comm_pr_1", "sale_location", "specific_loc"}
    (alone,), _ = one([DESCRIPTION])
    assert "Auction sale record" not in dict(pairs(alone))


@pytest.mark.parametrize("text", ["12, rue Laffitte", "boulevard Haussmann 3", "45 New Bond Street", "New Bond Street", "Kalverstraat 92", "Kalverstraat",
                                  "Rue de la Paix", "Herengracht", "Kaiserallee", "Von der Heydtstraße", "Tél. 12", "Téléphone Louvre", "Telefoon",
                                  "Phone Mayfair", "Telefon", "Fernruf", "Wien, XIX., Hohe Warte 46"])
def test_an_address_or_telephone_is_recognised(text):
    assert X.address_like(text)


@pytest.mark.parametrize("text", ["Old Bond St.", "St James's St", "Park Ave", "Abbey Rd", "Soho Sq", "Berkeley Square", "Place Vendôme", "Pall Mall",
                                  "Broadway", "Unter den Linden", "Jungfernstieg", "Kurfürstendamm", "Quai Voltaire", "Cours Mirabeau", "Piazza di Spagna",
                                  "Via Condotti", "Calle Mayor", "Rembrandtplein", "Prins Hendrikkade", "Singel", "Avenue Matignon"])
def test_a_street_without_a_number_or_by_its_abbreviation_is_recognised(text):
    assert X.address_like(text) and X.ADDRESS_WORDS.search(text)


@pytest.mark.parametrize("text", ["Mr Van Dam à Rotterdam", "Rudolph Lepke", "Goupil & Cie", "Succursale de La Haye", "M. Knoedler & Co."])
def test_a_name_and_a_city_are_not_taken_for_an_address(text):
    assert not X.address_like(text)


def test_a_museum_record_shows_its_own_columns_and_its_people_under_their_roles():
    (record,), _ = one([NGA])
    assert record["kind"] == "museum_open" and record["id"] == "nga:0"
    assert pairs(record) == [("Accession number", "1937.1.2.c"), ("Title", "Saint James Major"), ("Attribution", "Grifo di Tancredi"), ("Wikidata item", "Q1"),
                             ("Ownership history", "By 1808 Artaud de Montor"), ("Constituent (previous owner)", "Mellon Trust"), ("Constituent", "No Role")]
    assert {(n["kind"], n["verbatim"]) for n in record["numbers"]} == {("inventory", "1937.1.2.c"), ("wikidata", "Q1")}
    assert record["source"] == {"name": "National Gallery of Art", "ref": "1937.1.2.c", "url": None, "licence": X.TERMS["museums_github"][1]}
    assert record["people"] == ["Grifo di Tancredi", "Mellon Trust", "No Role"] and "Artaud" in record["text"]


# mia:54114 as Mia's JSON gives it (null columns are dropped by the reader), in its own folder.
MIA_REAL = museum("mia_object", "mia:54114", "Pinched Lips", {
    "accession_number": "P.70.68.1", "artist": "Bruce Nauman; Printer: Aetna Studios, New York; Publisher: Castelli Graphics, New York",
    "classification": "Prints", "continent": "Americas", "country": "United States", "creditline": "The Francisca S. Winston Fund, by exchange",
    "curator_approved": 0, "dated": "1970", "department": "Arts of the Americas", "description": "",
    "dimension": "20 3/8 x 26 1/8 in. (51.75 x 66.36 cm) (image)\r\n26 1/8 x 26 1/8 in. (66.36 x 66.36 cm) (sheet)", "id": 54114, "image": "invalid",
    "image_copyright": "© Bruce Nauman / Artists Rights Society (ARS), New York", "inscription": "Signature", "life_date": "American, born 1941",
    "medium": "Color screenprint on coated paper", "nationality": "American", "object_name": "Print", "portfolio": "Studies for Holograms (a-e)",
    "provenance": "Castelli Graphics, New York (publisher); sold to MIA, 1970.", "restricted": 1, "rights_type": "In Copyright", "room": "Not on View",
    "signed": "In ink: B. Nauman", "title": "Pinched Lips", "object_id": "54114", "copy_place": "own_folder"})
# moma:2121 as MoMA's Artworks.csv gives it.
MOMA_REAL = museum("moma_artwork", "moma:2121", "Wind MIDI Controller (model WX7)", {
    "Title": "Wind MIDI Controller (model WX7)", "Artist": "Yasuhiro Kira", "ConstituentID": "3112", "ArtistBio": "(Japanese, born 1947)",
    "Nationality": "(Japanese)", "BeginDate": "(1947)", "EndDate": "(0)", "Gender": "(male)", "Date": "1986", "Medium": "ABS and acrylic plastic and aluminum",
    "Dimensions": "21 1/2 x 2 3/4 x 2\" (54.6 x 7 x 5.1 cm)", "CreditLine": "Gift of the manufacturer", "AccessionNumber": "104.1989",
    "Classification": "Design", "Department": "Architecture & Design", "DateAcquired": "1989-05-16", "Cataloged": "Y", "ObjectID": "2121",
    "URL": "https://www.moma.org/collection/works/2121", "Depth (cm)": "5.1", "Height (cm)": "54.6", "Width (cm)": "7.0"})
# tate:97407 as Tate's artwork_data.csv gives it.
TATE_REAL = museum("tate_artwork", "tate:97407", "Female Bust", {
    "id": "97407", "accession_number": "AR00242", "artist": "Warhol, Andy", "artistRole": "artist", "artistId": "2121",
    "title": "Female Bust, Two Children with Marbleised Background", "dateText": "1952", "medium": "Ink and watercolour on paper", "year": "1952",
    "acquisitionYear": "2009", "dimensions": "image: 688 x 560 mm", "width": "688", "height": "560", "units": "mm",
    "url": "http://www.tate.org.uk/art/artworks/warhol-female-bust-two-children-with-marbleised-background-ar00242"})


def test_mia_shows_its_own_columns_and_only_makers_as_the_artist():
    (record,), _ = one([MIA_REAL])
    shown = dict(pairs(record))
    for label, value in (("Dimension", MIA_REAL["values"][0]["payload"]["dimension"]), ("Portfolio", "Studies for Holograms (a-e)"), ("Continent", "Americas"),
                         ("Room", "Not on View"), ("Signed", "In ink: B. Nauman"), ("Provenance", "Castelli Graphics, New York (publisher); sold to MIA, 1970."),
                         ("Artist", MIA_REAL["values"][0]["payload"]["artist"])):
        assert shown[label] == value
    assert record["artist"] == "Bruce Nauman" and record["compare"]["artist"] == ["Bruce Nauman"]
    assert "Printer: Aetna Studios, New York" in record["people"] and record["source"]["url"] is None
    assert record["source"]["licence"] == X.TERMS["museums_github_mia"][1]
    assert X.mia_makers("Photographer: Robert Gene Wilcox") == ["Photographer: Robert Gene Wilcox"]


def test_moma_and_tate_show_their_measures_and_no_record_carries_another_museums_terms():
    (moma,), _ = one([MOMA_REAL])
    shown = dict(pairs(moma))
    assert (shown["BeginDate (artist life dates, as MoMA gives them)"], shown["EndDate (artist life dates, as MoMA gives them)"]) == ("(1947)", "(0)")
    assert (shown["Height (cm)"], shown["Width (cm)"], shown["Depth (cm)"]) == ("54.6", "7.0", "5.1")
    (tate,), _ = one([TATE_REAL])
    assert {k: v for k, v in pairs(tate) if k in ("Width", "Height", "Units")} == {"Width": "688", "Height": "560", "Units": "mm"}
    for record in (moma, tate, one([NGA])[0][0]):
        assert "Mia" not in record["source"]["licence"]


def test_nga_shows_each_link_date_after_its_person_and_smithsonian_names_its_artist(tmp_path):
    linked = museum("nga_object", "nga:6", "x", {"objectid": "6", "title": "x", "series": "Series A", "constituents": json.dumps(
        [{"role": "previous owner", "displaydate": "1936 - 1937", "beginyear": "1936", "endyear": "1937", "constituent": {"preferreddisplayname": "Mellon"}}])})
    (record,), _ = one([linked])
    assert pairs(record)[-5:] == [("Series", "Series A"), ("Constituent (previous owner)", "Mellon"), ("Constituent (previous owner), displaydate", "1936 - 1937"),
                                  ("Constituent (previous owner), beginyear", "1936"), ("Constituent (previous owner), endyear", "1937")]
    cc0 = {**SMITHSONIAN_SILENT, "values": [{**SMITHSONIAN_SILENT["values"][0], "payload": {**SMITHSONIAN_SILENT["values"][0]["payload"],
                                                                                         "metadata_usage": json.dumps({"access": "CC0"})}}]}
    (smithsonian,), _ = one([cc0])
    assert smithsonian["artist"] == "John Painter"


def test_a_record_with_no_title_is_named_by_its_identifier():
    (record,), _ = one([MOMA_UNTITLED])
    assert record["title"] == "Museum of Modern Art record 3" and pairs(record)[0] == ("Title", X.UNTITLED) and ("Title", "3") not in pairs(record)


def test_a_smithsonian_record_with_no_usage_field_is_a_reference_with_only_its_makers_and_number():
    (record,), tally = one([SMITHSONIAN_SILENT])
    # A reference may name its maker: the maker-labelled note is the artist, and the only person.
    assert record["artist"] == "John Painter" and "date" not in record["compare"] and record["text"] == "" and record["people"] == ["John Painter"]
    assert record["people"] == record["compare"]["artist"]
    assert pairs(record) == [("Artist", "John Painter"), ("Object number", "NPG.1")]
    body = json.dumps(record)
    assert not any(w in body for w in ("Jane Roe", "Jane Sitter", "1901", "X.9")) and record["source"]["licence"] == X.TERMS["smithsonian"][1]
    assert tally.values[("museum_open", "smithsonian name: Sitter", X.REFERENCE_DROPPED)] == 1
    assert tally.values[("museum_open", "smithsonian date: Date", X.REFERENCE_DROPPED)] == 1
    X.check_record(record)


def test_a_stated_restriction_is_withheld_not_shown_as_silence():
    records, tally = one([SMITHSONIAN_RESTRICTED])
    assert records == [] and tally.left[("smithsonian_record", X.TERMS["smithsonian_restricted"][1])] == 1
    for restriction in ("Restricted - Fully", "Restricted - Partly"):
        album = {**ALBUM, "values": [{**ALBUM["values"][0], "payload": {**ALBUM["values"][0]["payload"], "use_restriction": restriction}}]}
        records, tally = one([album])
        assert records == [] and tally.left[("nara_err_album", X.TERMS["nara_albums_restricted"][1])] == 1
    unstated = {**ALBUM, "values": [{**ALBUM["values"][0], "payload": {k: v for k, v in ALBUM["values"][0]["payload"].items() if k != "use_restriction"}}]}
    (record,), _ = one([unstated])
    assert record["source"]["note"] == X.REFERENCE_NOTE and pairs(record) == [("Title", ERR_ALBUM_RECORD["title"]), ("National Archives identifier", "7372996")]


def test_no_museum_record_names_a_place_it_does_not_state():
    for museum_doc in (NGA, YALE, SMITHSONIAN_SILENT, MOMA_UNTITLED):
        (record,), _ = one([museum_doc])
        assert "location" not in record["compare"]


@pytest.mark.parametrize("bad", [{"fields": [{"label": "Provenance", "value": "x"}]}, {"people": ["An Owner"]},
                                 {"compare": {"title": ["t"], "location": ["Yale University (LUX)"]}}, {"source_extra": {"disclaimer": "words"}}])
def test_the_check_refuses_a_reference_row_that_carries_more_than_a_reference(bad):
    (record,), _ = one([ERR])
    X.check_record(dict(record))
    broken = {**record, **{k: v for k, v in bad.items() if k != "source_extra"}}
    if "source_extra" in bad:
        broken["source"] = {**record["source"], **bad["source_extra"]}
    with pytest.raises(SystemExit, match="refused"):
        X.check_record(broken)


def test_open_free_text_with_address_words_is_shown_and_listed_for_a_reader():
    uk = {**UK, "blocks": [*UK["blocks"][:1], {"key": "p1", "kind": "page", "text": "The claimant wrote from 10 Downing Street.", "payload": {}}]}
    records, tally = one([NGA_ADDRESS, NGA, uk])
    assert "Old Bond Street" in records[0]["text"] and "Downing Street" in records[2]["text"]
    assert tally.flagged == {("museum_open", "National Gallery of Art"): 1, ("ruling", "UK Spoliation Advisory Panel"): 1}
    counts = {"kinds": []}
    X.add_streamed_counts(counts, tally)
    assert counts["streamed"]["address_words_in_open_text"] == {"file": X.ADDRESS_FILE, "records": [
        {"kind": "museum_open", "source": "National Gallery of Art", "count": 1}, {"kind": "ruling", "source": "UK Spoliation Advisory Panel", "count": 1}]}
    assert counts["streamed"]["reference_labels"]["err_card"] == list(X.REFERENCE_LABELS["err_card"])


def test_every_flagged_open_record_is_a_row_of_the_side_file(tmp_path):
    out, summary, rows, _folder = built(tmp_path)
    side, tally = tmp_path / X.ADDRESS_FILE, X.StreamTally()
    X.write(out, tmp_path / "records.sqlite", generation=GEN, code="abc", counts=summary, finding_rows=rows,
            streamed_records=X.stream_records([NGA_ADDRESS, NGA], set(), tally, every=True), tally=tally, side_path=side)
    lines = side.read_text(encoding="utf-8").splitlines()
    assert lines[0] == X.ADDRESS_FILE_HEADER.strip()
    assert lines[1:] == ["nga:5\tNational Gallery of Art\tOwnership history\tStreet\tSold to Agnew, Old Bond Street, London; bought by the museum"]
    db = sqlite3.connect(tmp_path / "records.sqlite")
    assert "Old Bond Street" in json.loads(db.execute("select body from records where id = 'nga:5'").fetchone()[0])["fields"][-1]["value"]


# Ownership texts in the shape of those the second sample listed (sample2/side_all.out), each with a numbered street
# address; the names and addresses are made up, so that no person's address is in the repository.
MIA_584 = ("When she was living in the rue Ravel she lived in the old hotel de Marsan 48 Quai de la Fontaine (Paris 5e) built during the "
           "seventeenth century.")
MIA_10477 = "D.K. Halloran, 31 E 72nd St. N.Y."
NGA_1103 = "Notes of an Interview Under Date of October 3rd, 1917, with Mrs. Pellham, 512 S. 21st St., Philada.,\" typescript"
NGA_52388 = "J.R. Ward-Linton of 1847 K Street"
NGA_71486 = "HENRY MARLOW, 227 W. 91 ST."
NGA_164944 = "his home at 38 Wexford Rd."
NGA_67 = "he was said to be from London--Saville Row in 1816, Portland Place in 1818 and 1820"


@pytest.mark.parametrize("text, kept", [
    (MIA_584, "the old hotel de Marsan [street address withheld] (Paris 5e) built"), (MIA_10477, "D.K. Halloran, [street address withheld] N.Y."),
    (NGA_1103, "with Mrs. Pellham, [street address withheld], Philada."), (NGA_52388, "J.R. Ward-Linton of [street address withheld]"),
    (NGA_71486, "HENRY MARLOW, [street address withheld]"), (NGA_164944, "his home at [street address withheld]")])
def test_a_numbered_street_address_in_museum_text_is_replaced_and_the_rest_kept(text, kept):
    value, spans = X.withhold_streets(text)
    assert kept in value and len(spans) == 1
    assert text[spans[0][0]].isdigit()


@pytest.mark.parametrize("text", [NGA_67, "measuring 27 square ells", "a letter of 19 January 1997 from Dr. Nicole", "the Rembrandt 185, representing St. Paul",
                                  "Sold to Agnew, Old Bond Street, London"])
def test_text_without_a_numbered_street_address_is_unchanged(text):
    assert X.withhold_streets(text) == (text, [])


@pytest.mark.parametrize("text", ["purchased 1937 via Duveen Brothers, New York", "sold for $25,000 via Duveen", "sold in 1921 place unknown",
                                  "lot 12 The Market Place", "the picture called \"12 The Market Place\" by its first owner",
                                  "sold by No. 5 Fifth Avenue Galleries", "no. 7 Kensington Gardens, a view"])
def test_a_year_a_price_a_lot_or_a_quoted_title_in_museum_text_is_not_an_address(text):
    # The code review's corruptions (CODE-REVIEW-119, A2)
    assert X.withhold_streets(text) == (text, [])


@pytest.mark.parametrize("text, kept", [
    ("his house at 64 Wexford Gate, London", "his house at [street address withheld], London"),
    ("lived at 52 Ashby Park until 1920", "lived at [street address withheld] until 1920"),
    ("from her rooms at 41 Piccadilly", "from her rooms at [street address withheld]"),
    ("the dealer at Via Fontana 61, Rome", "the dealer at [street address withheld], Rome"),
    ("his flat, Avenue Morel 23, Paris", "his flat, [street address withheld], Paris"),
    ("Herr Brandt, Lindenstr. 4, Berlin", "Herr Brandt, [street address withheld], Berlin"),
    ("Frau Kessel, Kurfürstendamm 52", "Frau Kessel, [street address withheld]"),
    ("ask Mr. Hale, Telephone 212 555 0142, for the file", "ask Mr. Hale, [telephone number withheld], for the file"),
    ("sold by 5 Fifth Avenue Galleries", "sold by [street address withheld] Galleries"),
    ("He wrote \"a memorandum about the pictures I keep in my house at 31 Elm St. in the city\"",
     "He wrote \"a memorandum about the pictures I keep in my house at [street address withheld] in the city\"")])
def test_more_forms_of_a_numbered_address_or_a_telephone_number_are_replaced(text, kept):
    assert X.withhold_streets(text)[0] == kept


def test_the_search_text_carries_the_replaced_text():
    nga = museum("nga_object", "nga:7", "x", {"objectid": "7", "title": "x", "provenancetext": "Mrs. Pellham, 512 S. 21st St., Philadelphia; sold 1930."})
    (record,), tally = one([nga])
    assert X.STREET_WITHHELD in record["text"] and "512 S." not in record["text"] and "512 S." not in json.dumps(record["fields"])
    assert tally.streets[("museum_open", "National Gallery of Art")] == 1


def test_the_side_file_lists_every_match_with_the_withheld_span_masked(tmp_path):
    mia = museum("mia_object", "mia:584", "Portrait", {"title": "Portrait", "accession_number": "1", "provenance": MIA_584, "copy_place": "own_folder"})
    out, summary, rows, _folder = built(tmp_path)
    side, tally = tmp_path / X.ADDRESS_FILE, X.StreamTally()
    X.write(out, tmp_path / "records.sqlite", generation=GEN, code="abc", counts=summary, finding_rows=rows,
            streamed_records=X.stream_records([mia], set(), tally, every=True), tally=tally, side_path=side)
    lines = side.read_text(encoding="utf-8").splitlines()[1:]
    assert [line.split("\t")[3] for line in lines] == ["rue", X.MASK]
    assert all("48 Quai" not in line and "Fontaine" not in line for line in lines) and X.MASK in lines[1].split("\t")[4]
    body = json.loads(sqlite3.connect(tmp_path / "records.sqlite").execute("select body from records where id = 'mia:584'").fetchone()[0])
    assert dict(pairs(body))["Provenance"] == MIA_584.replace("48 Quai de la Fontaine", X.STREET_WITHHELD)
    meta = json.loads(dict(sqlite3.connect(tmp_path / "records.sqlite").execute("select key, value from meta"))["counts"])["streamed"]
    assert meta["street_addresses_withheld_in_text"] == [{"kind": "museum_open", "source": "Minneapolis Institute of Art", "count": 1}]


@pytest.mark.parametrize("name", ["M. Ch. Hartwell, 41, Picadilly Londres", "Mme Bertin 23 Chaussée de la Fontaine, Passy",
                                  "Sir Lionel Ashcombe, 64 Wexford Gate, London", "M. C. S. Tavernier, 52 Ashby Park, Londres W",
                                  "M. L. Desrosiers, 9 Villa Moreau", "M. D. Ortega, Saavedra 259 Buenos Aires", "M. Picot 4 cité fleurie"])
def test_a_goupil_name_with_a_house_number_or_street_is_withheld(name):
    # The shapes of G-1663, G-5926, G-34324, G-40053, G-39717, G-42733, G-1195 (sample2/goupil_names.out), with made-up names and streets
    assert X.name_address(name)


@pytest.mark.parametrize("name", ["Mr Smith 12a High Holborn", "M. Lenoir, 7bis Montmartre", "M. Brun, 14ter Batignolles", "No. 4 Hyde Park Gate",
                                  "12. Kensington Gore", "5 the Boltons", "Herrn Müller, Tiergartenstr. 4", "c/o Agnew, 43 Old Bond St W"])
def test_a_name_with_a_lettered_number_a_label_or_a_dotted_street_is_withheld(name):
    # The code review's leaks (CODE-REVIEW-119, A1): made-up names in the shapes it worked through.
    assert X.name_address(name) and X.note_address(name if X.PERSON_TITLE.search(name) or X.street_or_phone_word(name) else "M. X, " + name)


@pytest.mark.parametrize("value", ["Vente Hôtel Drouot 12 mai 1890", "Vente 3 March 1890", "Auktion 12. Mai 1890", "veiling 4 Mei 1890",
                                   "Exposition 1900 Paris", "Durand-Ruel 1872", "Salon 1878", "Christie's 1902", "Fr 800", "Payé 800 Francs",
                                   "Toile 36 × 104"])
def test_a_date_a_year_a_price_or_a_size_is_no_house_number(value):
    assert not X.name_address(value) and not X.note_address(value)


@pytest.mark.parametrize("value", ["Paysage, 2 Figures", "Livre 3 Page 45", "Compte à 1/2 avec Glaenzer, 3 Tableaux"])
def test_a_count_in_a_note_without_a_persons_title_is_kept(value):
    assert not X.note_address(value)
    assert X.note_address("M. Lenoir, 12 Hyde Park Gate")


@pytest.mark.parametrize("name", ["M. Velten St Petersbourg", "M. Velten St. Petersbourg", "M. Tel", "Mr Van Dam à Rotterdam", "Marchant & Co",
                                  "Fo 241 31/07/1901 Compte à 1/2 avec Glaenzer & Chatain", "vendu le 3 mai 1902", "for numbers 27564a - 27564h"])
def test_a_goupil_name_or_note_without_an_address_is_kept(name):
    # G-4516, G-4734, G-12761, G-1, G-38770, G-40013 (sample2/goupil_names.out and goupil.jsonl)
    assert not X.name_address(name)


def test_a_withheld_goupil_buyer_keeps_its_field_and_a_kept_one_shows():
    entry = {**GOUPIL_SHARE, "values": [{**GOUPIL_SHARE["values"][0], "payload": {**GOUPIL_SHARE["values"][0]["payload"],
                                                                               "buyer_names": ["M. L. Desrosiers, 9 Villa Moreau", "M. Velten St Petersbourg"]}}]}
    (record,), tally = one([entry])
    assert [v for k, v in pairs(record) if k == "Buyer Name"] == [X.WITHHELD_VALUE, "M. Velten St Petersbourg"]
    assert tally.values[("goupil", "buyer_names", X.ADDRESS_REASON)] == 1


def test_made_titles_say_they_are_made():
    for made in (DESCRIPTION, REGISTRY, UK, AT_EN, MOMA_UNTITLED):
        (record,), _ = one([made], existing={"sale:D-A50"})
        assert pairs(record)[0] == ("Title", X.UNTITLED)
    for stated in (NGA, RU, ENTRY, SNK, GOUPIL, ERR):
        (record,), _ = one([stated])
        assert ("Title", X.UNTITLED) not in pairs(record)


def test_the_run_prints_the_snapshot_kinds_it_did_not_stream():
    tally = X.StreamTally()
    list(X.held_documents(E.versions(), set(), tally))
    table = X.not_streamed_table(tally)
    assert "french_notice\t1" in table and "stated_number\t2" in table


def test_yale_and_err_cards_are_references_only():
    (yale,), _ = one([YALE])
    assert pairs(yale) == [("Accession number", "1961.18.1"), ("Maker", "Unknown, Spanish")]
    assert "Madrid" not in json.dumps(yale) and "Yale University Art Gallery" not in json.dumps(yale["fields"]) and yale["text"] == ""
    (card,), _ = one([ERR])
    assert pairs(card) == [("Title", "Frau mit Ziege"), ("Artist", "Courbet"), ("Inventory No.", "Ka 1"), ("Munich No.", "403/2"), ("Card", "102")]
    assert not any(word in searchable(card) + json.dumps(card["fields"], ensure_ascii=False) for word in ("Kann", "Lager Peter", "1941-02-01", "Beschlagnahmt", "Eine Frau"))
    assert card["source"]["note"] == X.REFERENCE_NOTE and "material" not in card["compare"]


def test_a_goupil_entry_shows_getty_columns_marks_what_it_withholds_and_shows_no_parser_flag():
    (record,), tally = one([GOUPIL])
    assert record["kind"] == "goupil" and record["title"] == "Dessous de porte Cliché n° 459-495" and record["artist"] == "Lancret"
    withheld = X.WITHHELD_VALUE
    assert pairs(record) == [
        ("PI Record No.", "G-40013"), ("Stock book number (stock_book_no_1)", "15"), ("Goupil's stock number (stock_book_gno_1)", "27564f"),
        ("Stock book page (stock_book_pg_1)", "78"), ("Stock book row (stock_book_row_1)", "11"), ("Title", "Dessous de porte Cliché n° 459-495"),
        ("Artist Name", "Lancret"), ("Entry Date-Year", "1902"), ("Entry Date-Month", "3"), ("Entry Date-Day", "20"),
        ("Stock book entry (book : stock number : page : row, joined by this export)", "15:27564f:78:11"), ("goupil_object_ID (groups the entries of one work)", "g-object-20823"),
        ("goupil_event_ord", "1"), ("Art. Authority", "LANCRET, NICOLAS"), ("Nationality", "French"), ("STAR Rec No", "640"), ("Artist ULAN ID", "500029432"),
        ("Genre", "Genre"), ("Object Type", "Peinture"), ("Dimensions", "Toile seule 36 X 104#50 X 112"),
        ("Seller Name", "Chezelles"), ("Seller Name", "Schorstein"), ("Sell Auth Loc", withheld), ("Sell Auth Loc", withheld),
        ("Sell Auth Mod", "for"), ("Sell Auth Mod", "through"), ("Cost Code", "PANNXZ"), ("Cost, as Getty decodes the price code (Cost Translation)", "150000"),
        ("Transaction", "Vendu"), ("Sale Date-Year", "1902"), ("Sale Date-Month", "7"), ("Sale Date-Day", "9"), ("Buyer Name", withheld),
        ("Price Code 1", "RANXZ"), ("Price Amount 1", "25000"), ("Price Currency 1", "francs"), ("Price Note 1", "for numbers 27564a - 27564h"),
        ("Verbatim Notes", withheld), ("Source", X.GOUPIL_CREDIT)]
    body = json.dumps(record, ensure_ascii=False)
    # No withheld address anywhere in the record (fields, people, compare, numbers, search text, source).
    assert not any(w in body for w in ("Faubourg", "Dorval", "Pavert", "Vigne", "Place Clermont"))
    # No dealer field and no parser flag among the fields; the kind's label "Dealer stock book entry (Goupil)" is not a field.
    fields = json.dumps(record["fields"], ensure_ascii=False)
    assert not any(w in fields for w in ("Dealer", "exact", "unit not stated", "editorial", "Goupil 27564f:"))
    assert record["source"]["name"] == X.GOUPIL_SOURCE and "Dorval" not in " ".join(record["people"])
    assert (tally.values[("goupil", "buyer_names", X.ADDRESS_REASON)], tally.values[("goupil", "seller_authority_locations", X.ADDRESS_REASON)],
            tally.values[("goupil", "verbatim_notes", X.ADDRESS_REASON)]) == (1, 2, 1)
    assert [(n["kind"], n["verbatim"]) for n in record["numbers"]] == [("goupil", "G-40013")]


def test_a_goupil_name_share_and_dated_note_are_kept_when_they_hold_no_street_word():
    (record,), tally = one([GOUPIL_SHARE])
    shown = pairs(record)
    for pair in (("Title", "Boulevard pereire Hiver"), ("Buyer Name", "Marchant & Co"), ("Buy Auth Addr", "Londres"), ("Joint Own", "Glaenzer"),
                 ("Joint Own Sh (share owned)", "1/2"), ("Verbatim Notes", "Fo 241 31/07/1901 Compte à 1/2 avec Glaenzer & Chatain"),
                 ("Editor's Notes", "William Marchant a été le successeur de Goupil Londres en 1901 (source Tate Gallery website).")):
        assert pair in shown
    assert X.WITHHELD_VALUE not in json.dumps(record, ensure_ascii=False) and not tally.values


def test_an_album_has_one_record_with_its_album_and_the_archives_notes():
    records, tally = one([ALBUM, ALBUM_AGAIN])
    assert [r["id"] for r in records] == ["nara-err-album:7372996"] and tally.left[("nara_err_album", X.ALBUM_AGAIN)] == 1
    assert pairs(records[0]) == [("Title", ERR_ALBUM_RECORD["title"]), ("National Archives identifier", "7372996"),
                                 ("Part of", "Einsatzstab Reichsleiter Rosenberg (ERR) Photograph Album Number Seven"), ("Level of description", "item"),
                                 ("Use restriction", "Unrestricted"), ("Number of digital objects listed (counted by this export)", "2")]
    assert records[0]["numbers"][0]["kind"] == "naid" and "record_verbatim" not in json.dumps(records[0])


def test_a_record_that_is_not_an_err_or_hitler_album_is_left_out_with_its_parent():
    records, tally = one([STROOP, ALBUM])
    assert [r["id"] for r in records] == ["nara-err-album:7372996"]
    assert tally.left[("nara_err_album", X.NOT_AN_ALBUM + "USA Exhibit 275")] == 1
    scoped = {**ERR_ALBUM_RECORD, "scopeAndContentNote": "This photograph album contains photographs created by the staff of the ERR.",
              "generalNotes": ["A note of the Archives."]}
    (record,), _ = one([album_doc(scoped)])
    assert ("Scope and content note", scoped["scopeAndContentNote"]) in pairs(record) and ("General note", "A note of the Archives.") in pairs(record)


WD = "http://www.wikidata.org/entity/"
# Rows of wikidata_rows as the sample read them: Q117248155's creator is a blank node (Wikidata's unknown value);
# Q40430281 (Hermann Abels) is typed a person.
UNKNOWN_CREATOR = doc("wd_item_fields", "wikidata-item:Q117248155", "wd-item-fields", "Text, Folio 143 (recto)", [("record", "wd_item_fields", {
    "qid": "Q117248155", "url": "https://www.wikidata.org/wiki/Q117248155", "rows": 1, "label_values": ["Text, Folio 143 (recto)"],
    "type_values": [WD + "Q3305213"], "creator_values": ["http://www.wikidata.org/.well-known/genid/df1156b35cdcd0fe4ae975628ed8964f"],
    "inception_values": ["1119-01-01T00:00:00Z"], "inventory_values": ["1938.301.143.a"], "terms": "unchecked"})])
CREATOR_ID = doc("wd_item_fields", "wikidata-item:Q19913306", "wd-item-fields", "A painting", [("record", "wd_item_fields", {
    "qid": "Q19913306", "url": "https://www.wikidata.org/wiki/Q19913306", "rows": 1, "label_values": ["A painting"],
    "type_values": [WD + "Q3305213"], "creator_values": [WD + "Q1342924"], "terms": "unchecked"})])
PERSON = doc("wd_item_fields", "wikidata-item:Q40430281", "wd-item-fields", "Hermann Abels", [("record", "wd_item_fields", {
    "qid": "Q40430281", "url": "https://www.wikidata.org/wiki/Q40430281", "rows": 1, "label_values": ["Hermann Abels"], "type_values": [WD + "Q5"],
    "terms": "unchecked"})])


def test_wikidata_records_are_references_only():
    (entry,), _ = one([ENTRY])
    assert pairs(entry) == [("Item", "Q6"), ("Label", "Landschaft mit Tobias"), ("Label", "Landscape with Tobias"), ("Inventory number", "2007.223.32"),
                            ("Type", X.NO_TYPE)]
    assert entry["kind_label"] == X.UNTYPED_LABEL
    assert entry["source"]["note"] == X.REFERENCE_NOTE and entry["source"]["licence"] == X.TERMS["wikidata"][1]
    (registry,), _ = one([REGISTRY])
    assert registry["id"] == "wikidata-item:Q20~wd-registry:lostart:542126" and registry["title"] == "Wikidata item Q20, lostart number 542126"
    assert pairs(registry) == [("Title", X.UNTITLED), ("Item", "Q20"), ("Registry", "lostart"),
                               (X.REGISTRY_PROPERTY_LABEL, "Wikidata property P1428"),
                               (X.REGISTRY_NAME_LABEL, "Lost Art database identifier"), ("Number in the registry", "542126")]
    X.check_record(entry)
    X.check_record(registry)


def test_a_registry_code_with_no_name_in_the_table_shows_the_code_alone():
    unnamed = {**REGISTRY, "values": [{**REGISTRY["values"][0], "payload": {**REGISTRY["values"][0]["payload"], "registry": "xyz"}}]}
    (record,), _ = one([unnamed])
    assert ("Registry", "xyz") in pairs(record) and X.REGISTRY_NAME_LABEL not in dict(pairs(record)) and X.REGISTRY_PROPERTY_LABEL not in dict(pairs(record))
    assert X.REGISTRY_NAMES["mccp"] == "Munich Central Collecting Point number" and "mnr" not in X.REGISTRY_NAMES


GENID = "http://www.wikidata.org/.well-known/genid/6fc8625b559a54777d976de9b2c4c809"


def test_the_unknown_value_is_dropped_from_every_field_and_an_untyped_item_says_so():
    # Q111417085 (an unknown inception) and Q131564818 (an unknown inventory number), as the sample read them; and
    # Q130296797, the porcelain service whose row states no type.
    unknown = doc("wd_item_fields", "wikidata-item:Q111417085", "wd-item-fields", "x", [("record", "wd_item_fields", {
        "qid": "Q111417085", "url": "https://www.wikidata.org/wiki/Q111417085", "rows": 1, "label_values": ["A painting"], "type_values": [WD + "Q3305213"],
        "inception_values": [GENID], "inventory_values": [GENID, "INV 1"], "terms": "unchecked"})])
    (record,), tally = one([unknown])
    assert "genid" not in json.dumps(record) and ("Inventory number", "INV 1") in pairs(record) and record["kind_label"] == "Wikidata painting record"
    assert (tally.values[("wikidata_entry", "inception", X.UNKNOWN_VALUE)], tally.values[("wikidata_entry", "inventory", X.UNKNOWN_VALUE)]) == (1, 1)
    service = doc("wd_item_fields", "wikidata-item:Q130296797", "wd-item-fields", "26 Teile des Statthalter Service", [("record", "wd_item_fields", {
        "qid": "Q130296797", "url": "https://www.wikidata.org/wiki/Q130296797", "rows": 1, "label_values": ["26 Teile des Statthalter Service"],
        "terms": "unchecked"})])
    (record,), _ = one([service])
    assert ("Type", X.NO_TYPE) in pairs(record) and record["kind_label"] == X.UNTYPED_LABEL and "painting" not in record["kind_label"]
    X.check_record(record)


def test_an_album_shows_the_archives_english_subtitle():
    # 7373037 as err_albums_mmf.jsonl gives its title and subtitle.
    record = {**ERR_ALBUM_RECORD, "naId": 7373037, "title": "Boucher, Francois; \"Liebesszene am Brunnen\" - R 863", "subtitle": "[Love Scene at the Well]"}
    (shown,), _ = one([album_doc(record)])
    assert pairs(shown)[:3] == [("Title", record["title"]), ("Subtitle", "[Love Scene at the Well]"), ("National Archives identifier", "7373037")]


def test_built_values_say_in_their_label_that_this_export_built_them():
    (album,), _ = one([ALBUM])
    assert ("Number of digital objects listed (counted by this export)", "2") in pairs(album)
    (goupil,), _ = one([GOUPIL])
    assert "Stock book entry (book : stock number : page : row, joined by this export)" in dict(pairs(goupil))
    mnr = {**REGISTRY, "values": [{**REGISTRY["values"][0], "payload": {**REGISTRY["values"][0]["payload"], "registry": "mnr", "registry_id": "MNR00729"}}]}
    (record,), _ = one([mnr])
    assert dict(pairs(record))[X.REGISTRY_PROPERTY_LABEL] == "Wikidata property P10039" and X.REGISTRY_NAME_LABEL not in dict(pairs(record))


def test_a_wikidata_creator_is_never_a_link_or_an_unknown_value_and_people_are_not_paintings():
    (unknown,), tally = one([UNKNOWN_CREATOR])
    assert unknown["artist"] is None and unknown["people"] == [] and "genid" not in json.dumps(unknown)
    assert tally.values[("wikidata_entry", "creator", X.UNKNOWN_CREATOR)] == 1
    assert ("Inception, as Wikidata returns it", "1119-01-01T00:00:00Z") in pairs(unknown) and "date" not in unknown["compare"]
    (by_id,), _ = one([CREATOR_ID])
    assert ("Creator (identifier only)", "Wikidata item Q1342924") in pairs(by_id) and by_id["artist"] is None and by_id["people"] == []
    assert "http" not in json.dumps(by_id["fields"])
    records, tally = one([PERSON])
    assert records == [] and tally.left[("wd_item_fields", "the row's type is a person (Q5), not a painting")] == 1
    for record in (unknown, by_id):
        X.check_record(record)


def readable(rid):
    """What the frontend puts in an address (frontend/src/Workbench.tsx ``readable``), as the server decodes it."""
    return unquote(quote(rid, safe="-_.!~*'()").replace("%3A", ":").replace("%2F", "/"))


def test_no_two_fixture_documents_share_an_id_and_every_id_survives_an_address(tmp_path):
    from tests.test_museum_open_data import fill
    from tests.test_wikidata_sources import held
    fill(tmp_path / "museums")
    # Each set of fixtures is one run's input; the sets copy each other's documents, so they are checked one by one.
    for docs in (ALL, X.museum_documents(tmp_path / "museums", collections.Counter()), X.wikidata_documents(held(tmp_path / "wd"), collections.Counter())):
        ids = [r["id"] for r in X.stream_records(docs, set(), X.StreamTally(), every=True)]
        assert len(ids) == len(set(ids)) > 1
        for rid in ids:
            assert readable(rid) == rid and not set(rid) & set(", []#/ ")
            assert unquote(quote(rid, safe="")) == rid


def test_a_record_id_part_never_holds_the_joiner():
    assert X.record_id("goupil:G-1~30cf3dd6") == "goupil:G-1%7E30cf3dd6"
    assert X.joined_id("a~b", "c") != X.joined_id("a", "b~c")
    raw = ["openartdata:GERMANY:Becker, Josef [Robert]#2", "na_snk:I/---#3", "commons-file:A B.jpg", "a%2Cb", "a,b"]
    assert len({X.record_id(r) for r in raw}) == len(raw)


def test_the_real_readers_fixtures_give_records_and_their_skip_counts(tmp_path):
    from tests.test_museum_open_data import fill
    from tests.test_wikidata_sources import held
    root = tmp_path / "data"
    fill(root)
    tally = X.StreamTally()
    museums = {r["id"]: r for r in X.stream_records(X.museum_documents(root, tally.readers["museums"]), set(), tally, every=True)}
    assert tally.written["museum_open"] == len(museums) == 12 and tally.left[("mia_object", X.MIA_SECOND_COPY)] == 1
    assert tally.readers["museums"]["mia_files_left_out_empty"] == 1 and tally.readers["museums"]["moma_rows_left_out_repeated_object_id"] == 1
    assert ("Provenance", "[Art dealer, London; sold to Brooks]; Ella S. Martin, Minneapolis (1910; given to Mia).") in pairs(museums["mia:1"])
    saam = museums["smithsonian:saam_1"]
    assert ("Provenance", "John Doe, New York, 1920") in pairs(saam) and saam["source"]["licence"] == X.TERMS["smithsonian_cc0"][1]
    assert museums["yale:a1"]["source"]["note"] == X.REFERENCE_NOTE and museums["yale:a1"]["text"] == ""
    wd_root = held(tmp_path / "wd")
    records = {r["id"]: r for r in X.stream_records(X.wikidata_documents(wd_root, tally.readers["wikidata"]), set(), tally, every=True)}
    assert collections.Counter(r["kind"] for r in records.values()) == {"wikidata_entry": 3, "wikidata_registry": 2, "goupil": 2, "err_card": 2}
    assert tally.left[("wd_item_fields", "the row's type is a person (Q5), not a painting")] == 1
    assert tally.left[("nara_err_album", X.NOT_AN_ALBUM + "the record names no parent")] == 3
    assert tally.readers["wikidata"]["err_index_rows_left_out_status_502"] == 1
    for record in (*museums.values(), *records.values()):
        X.check_record(record)


def test_the_meta_says_per_kind_what_was_written_left_out_and_under_which_licence(tmp_path):
    out, summary, rows, _folder = built(tmp_path)
    tally = X.StreamTally()
    tally.readers["museums"]["mia_files_left_out_empty"] = 1
    X.write(out, tmp_path / "records.sqlite", generation=GEN, code="abc", counts=summary, finding_rows=rows,
            streamed_records=X.stream_records([*ALL, NL, ALBUM_AGAIN], set(), tally, every=False), tally=tally)
    meta = json.loads(dict(sqlite3.connect(tmp_path / "records.sqlite").execute("select key, value from meta"))["counts"])["streamed"]
    kinds = {k["kind"]: k for k in meta["kinds"]}
    assert kinds["ruling"]["written"] == 3 and kinds["ruling"]["shown_as"] == ["open", "reference only"]
    assert kinds["ruling"]["licences"] == sorted({X.TERMS["uk_sap"][1], X.TERMS["at_beirat"][1]})
    assert {v["column"] for v in kinds["goupil"]["values_left_out"]} == {"buyer_names", "seller_authority_locations", "verbatim_notes"}
    assert {(e["doc_kind"], e["count"]) for e in meta["left_out"]} >= {("nl_committee_advice", 1), ("nara_err_album", 1)}
    assert meta["readers"]["museums"] == {"mia_files_left_out_empty": 1}


def test_the_snapshots_older_kinds_are_counted_not_dropped():
    tally = X.StreamTally()
    assert list(X.held_documents(E.versions(), set(), tally)) == []
    assert tally.not_streamed["french_notice"] == 1 and sum(tally.not_streamed.values()) == len(E.versions())


def test_a_kind_the_export_has_no_rule_for_stops_naming_the_document_and_its_file():
    strange = doc("brand_new_kind", "x:1", "f", "t", [("v", "brand_new_kind", {"source_file": "records/new.jsonl"})])
    with pytest.raises(SystemExit, match=r"brand_new_kind, x:1 from records/new.jsonl"):
        one([strange])


def test_a_document_that_cannot_be_read_stops_naming_it_and_the_failed_run_leaves_no_part_file(tmp_path):
    broken = doc("ru_lostart_object", "ru_lostart:object:9", "object", "x", [("object", "lost_object_entry", {"file": "records/ru_lostart/html/p.html.gz"})])
    with pytest.raises(SystemExit, match=r"ru_lostart:object:9 \(ru_lostart_object\) from records/ru_lostart/html/p.html.gz"):
        one([broken])
    out, summary, rows, _folder = built(tmp_path)
    part = tmp_path / "records.sqlite.part"
    with pytest.raises(SystemExit):
        X.write_or_remove(out, part, generation=GEN, code="abc", counts=summary, finding_rows=rows,
                          streamed_records=X.stream_records([UK, broken], set(), X.StreamTally(), every=True), tally=X.StreamTally())
    assert not part.exists()


def built(tmp_path):
    root = tmp_path / "data"
    for name in ("commons/a.jpg", "commons/b.jpg", "nara/f.jpg", "nara/b.jpg"):
        path = root / "images" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
    folder = tmp_path / "folder"
    (folder / "images").mkdir(parents=True)
    out, summary, rows = X.build(E.ROWS, E.versions() + [UK, NL, RU], E.CARDS, E.PAGES, F.Images(root, folder), E.FINDINGS)
    return out, summary, rows, folder


def rows_of(path, ids):
    db = sqlite3.connect(path)
    marks = ",".join("?" * len(ids))
    return ([tuple(r) for r in db.execute(f"select * from records where id in ({marks}) order by id", ids)],
            [tuple(r) for r in db.execute(f"select * from numbers where record_id in ({marks}) order by record_id, kind, norm", ids)],
            [tuple(r) for r in db.execute(f"select * from search where record_id in ({marks}) order by record_id", ids)],
            json.loads(dict(db.execute("select key, value from meta"))["counts"]))


def test_the_kinds_written_before_are_unchanged(tmp_path):
    before_dir, after_dir = tmp_path / "before", tmp_path / "after"
    before_dir.mkdir()
    after_dir.mkdir()
    out, summary, rows, _ = built(before_dir)
    ids = sorted(out.records)
    assert {k["kind"]: k["count"] for k in summary["kinds"]} == {"card": 3, "notice": 1, "wikidata": 2, "museum": 1, "ledger": 1, "photo": 1, "sale": 0, "sale_lot": 0}
    X.write(out, before_dir / "records.sqlite", generation=GEN, code="abc", counts=summary, finding_rows=rows)
    out, summary, rows, _ = built(after_dir)
    tally = X.StreamTally()
    X.write(out, after_dir / "records.sqlite", generation=GEN, code="abc", counts=summary, finding_rows=rows,
            streamed_records=X.held_documents(E.versions() + [UK, NL, RU], set(ids), tally), tally=tally)
    before, after = rows_of(before_dir / "records.sqlite", ids), rows_of(after_dir / "records.sqlite", ids)
    assert before[:3] == after[:3]
    assert after[3]["kinds"][:len(X.KINDS)] == before[3]["kinds"]
    assert [k["kind"] for k in after[3]["kinds"][len(X.KINDS):]] == list(X.STREAMED_KINDS)
    streamed = {k["kind"]: k["count"] for k in after[3]["kinds"][len(X.KINDS):]}
    assert (streamed["ruling"], streamed["lost_object"], sum(streamed.values())) == (1, 1, 2)
    db = sqlite3.connect(after_dir / "records.sqlite")
    assert db.execute("select count(*) from search where search match 'Портрет'").fetchone()[0] == 1
    assert db.execute("select kind from records where id = 'uk_sap:123'").fetchone()[0] == "ruling"


@pytest.mark.parametrize("text, shown", [
    ('label on the back: "46 Chesterfield Rd." in ink', 'label on the back: "[street address withheld]" in ink'),
    ("the artist's label, Oakland, (510) 555-0142", "the artist's label, Oakland, [telephone number withheld]"),
    ("write to the estate at +44 20 7946 0958 for terms", "write to the estate at [telephone number withheld] for terms"),
    ("study records: someone.else@example.org, 2019", "study records: [e-mail address withheld], 2019")])
def test_a_quoted_address_a_bare_telephone_number_and_an_email_are_withheld(text, shown):
    # The independent check of export 9 (lane m3, x5/proofs): nga:164944, nga:207811, mia:148185
    assert X.withhold_streets(text)[0] == shown


@pytest.mark.parametrize("name", ["M. Dupont, 60 de Courcelles", "M. D. Uriburn, Delicias 1807, Santiago", "Mme Erard 1 rond point", "Sir H. Philipson, 77 Lancaster Gate",
                                  "M. D. Uriburn, 1958 Juncal, Buenos Aires"])
def test_a_person_named_by_a_title_with_a_number_in_the_value_is_withheld(name):
    assert X.name_address(name)


@pytest.mark.parametrize("name", ["M. Dupont", "Knoedler & Co., New York", "Durand-Ruel 1872", "Vente 3 March 1890", "Sir Robert Witt (1872-1952)", "Lord Duveen, 1928"])
def test_a_name_with_no_number_or_with_no_person_title_is_kept(name):
    assert not X.name_address(name)


# The independent re-check of export 11 (lane m3, x7/proofs): G-22800 and four more, G-4061, nga:213486 and 43 more.
@pytest.mark.parametrize("name", ["Lebrun, 15 ue du Colisée", "Mme Erard 60 de Courcelles", "Durand 7rue Laffitte", "F. Martin, 34 bd Haussmann près de Lyon", "Faure, 12 ferme des Mathurins"])
def test_a_house_number_before_a_street_with_no_street_word_is_withheld_in_a_name(name):
    assert X.name_address(name)


@pytest.mark.parametrize("name", ["Sir John Smith, 7th Bart.", "M. Petit voir n°751", "Lord Duveen, 1928", "Sir Robert Witt (1872-1952)", "Vente du 12 mai 1890", "Exposition de 1900"])
def test_an_ordinal_a_number_after_a_number_word_and_a_date_withhold_no_name(name):
    assert not X.name_address(name)


def test_an_artist_value_that_goes_on_to_an_address_is_withheld_and_a_plain_one_is_kept():
    assert X.maker_address("Ph. Rousseau, Kaiserstrasse 11") and X.maker_address("Ph. Rousseau 11 Kaiserdamm bei Berlin")
    assert not X.maker_address("Villa") and not X.maker_address("VILLA, ÉMILE")
    assert not X.maker_address("Rousseau, Philippe") and not X.maker_address("Rousseau, Ph. (1816-1887)") and not X.maker_address("Brueghel, Jan, 2e")


@pytest.mark.parametrize("text", ["U. Schmidt-Dessauer, KAISER-FRIEDRICH-RING 25, TEL. 02 11/57 12 34", "Atelier, telefon 61234", "B. J. Fishman, PHOTOGRAPHER, 1432 37TH STREET, 201 - 865-0142",
                                  "studio stamp: Plaza 3-4851", "Fernruf 2 34 56", "call (510) 555-0142"])
def test_a_text_with_a_telephone_number_in_any_written_form_is_seen(text):
    assert X.holds_phone(text, "Inscription")


@pytest.mark.parametrize("text", ["LEON LEVINSTEIN / 211 E. 21ND ST. / PH 475-0142", "A. T. MITCHELL / PHOTOGRAPHER / PHONE 2391 WACO, TEXAS", "BRONX, N.Y. 10451 / 293-0142", "Washington, D.C. 20002 / 547-0142 / $25"])
def test_a_local_number_on_a_stamp_is_a_telephone_number(text):
    assert X.holds_phone(text, "Inscription") and X.holds_phone(text, "Markings")


@pytest.mark.parametrize("text", ["gelatin silver print, 12.5 x 20.3 cm", "Telephone, 1956, painted wood", "purchased 1937, accession 1985.123.4567", "f/5.6 at 1/250, 50@5.6", "Plaza Hotel 1958-1962"])
def test_a_size_a_date_and_an_accession_number_are_no_telephone_number(text):
    assert not X.holds_phone(text, "Inscription") and not X.holds_phone(text, "Medium")


def test_the_museums_own_numbers_and_patent_dates_are_no_telephone_number():
    assert not X.holds_phone("212-555.2001", "Accession number") and not X.holds_phone("12-345.1998,212-555.2001", "Accession number")
    assert not X.holds_phone("PATENTED: APRIL 12-1904 / JULY 3-1906", "Inscription") and not X.holds_phone("TU APR 3-1956", "Inscription")
    assert not X.holds_phone("1955-1960", "Markings")


def test_an_exposure_is_no_email_address_and_an_upper_case_ordinal_street_is_an_address():
    assert X.withhold_streets("exposure 50@5.6, see notes")[0] == "exposure 50@5.6, see notes"
    assert X.withhold_streets("stamped: 1432 37TH STREET, Union City")[0] == "stamped: [street address withheld], Union City"


# The independent check of run x8's code: what the second round withheld that it should not.
@pytest.mark.parametrize("text", ["Tel Aviv, 1948-1950; sold 1951", "Ph.D. 1956-1960, then curator", "Sold to Dealer 3-1956", "No. 123-4567", "Neg. 123-4567", "cat. 123-4567"])
def test_a_city_a_degree_a_month_and_year_and_a_catalogue_number_are_no_telephone_number(text):
    assert not X.holds_phone(text, "Inscription") and not X.holds_phone(text, "Provenance")


@pytest.mark.parametrize("name", ["3 tableaux Corot", "1 tableau Daubigny", "2 oeuvres de Millet", "Vente 12 mars Hôtel Drouot", "acheté 3 avec Boussod", "Vente du 12 mai 1890 Drouot"])
def test_a_count_of_pictures_and_a_sale_date_are_no_address_in_a_name(name):
    assert not X.name_address(name)


def test_an_artist_with_a_count_or_a_byname_is_kept_and_one_with_an_address_is_not():
    assert not X.maker_address("Rousseau 2 Tableaux") and not X.maker_address("Teniers 2 the younger")
    assert X.maker_address("Ph. Rumpf 11 Kellenhoff meg Franckfort a/m")


# The independent re-check of export 12 (lane m3, x8/proofs): stamp forms still printed, and values withheld for nothing.
@pytest.mark.parametrize("text", ["LEONARD FREED / AMSTERDAM / TELEF. 13 45 67", "stamp: teleton: 0211 4567", "Fernspr.: 2 34 56", "ALGONQUIN STUDIO / AL. 5-6142", "GARY WINOGRAND 332 0142", "PL 3-4851"])
def test_a_stamp_writes_a_telephone_number_in_these_forms_too(text):
    assert X.holds_phone(text, "Inscription")


@pytest.mark.parametrize("text", ["Heian period (794-1185)", "Tiffany & Co. / 925-1000", "TR:311-2014", "edition of 300 1975", "NO. 5-1234", "No 5-1234"])
def test_a_span_of_years_a_silver_mark_and_an_accession_number_are_no_telephone_number(text):
    assert not X.holds_phone(text, "Inscription") and not X.holds_phone(text, "Label")


@pytest.mark.parametrize("name", ["M. Petit voir n° 571", "M. Petit voir n°571", "M. Dupont (625)"])
def test_a_number_after_a_number_sign_and_a_number_in_brackets_withhold_no_name(name):
    assert not X.name_address(name)
