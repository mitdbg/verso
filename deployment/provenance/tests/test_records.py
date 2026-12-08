"""Records become versions and items; left-out records are counted; sizes are read carefully."""
import collections
import gzip
import json
from pathlib import Path

import yaml

from tests import _paths

from okg.substrate.concord.packs import extract, parse_pack  # noqa: E402
from provenance_sources import pop_notices, records as rec  # noqa: E402


def test_card_size_reads_common_forms_and_refuses_the_rest():
    head = "Subject: x\nMeasurements:\nMaterial:\n"
    assert rec.parse_card_size(head + "L\nW\nH\n32,5 x 24,5\noil\nWeight:")[:2] == ("32.5", "24.5")
    assert rec.parse_card_size(head + "109 : 143\ncanvas\nWeight:")[:2] == ("109", "143")
    assert rec.parse_card_size(head + "L\n58\nW 58\nH 79,5\nWeight:")[:2] == ("79.5", "58")
    assert rec.parse_card_size(head + "L\nW\nH\nWeight:") is None
    assert rec.parse_card_size(head + '20 x 30 in\nWeight:') is None
    assert rec.parse_card_size(head + "2 x 3\nWeight:") is None
    assert rec.parse_card_size(head + "L W 104 x 5th Inv. No.\nWeight:") is None
    assert rec.parse_card_size(head + "1104 x 50\nWeight:") is None
    assert rec.parse_card_size(head + "161, 5 X 124,5\nWeight:")[:2] == ("161.5", "124.5")
    assert rec.parse_card_size(head + "54+5 : 38\nWeight:")[:2] == ("54.5", "38")
    assert rec.parse_card_size(head + "56:5 44\nWeight:") is None
    assert rec.parse_card_size(head + "210 x 300 mm\nWeight:") is None
    assert rec.parse_card_size(head + "4,45 X 5,00 m\nWeight:") is None
    assert rec.parse_card_size("no such field 20 x 30") is None


def test_number_base_and_ranges():
    assert rec.number_base("9658/7") == "9658"
    assert rec.number_base("9658b") == "9658B"
    assert rec.card_numbers("9658B", {"9658B"}) == [("9658B", "exact")]
    assert rec.card_numbers("9658", {"9658"}) == [("9658", "exact")]
    assert rec.card_numbers("100-103", {"102", "999"}) == [("102", "range")]
    assert rec.card_numbers("1494/2", {"1494"}) == [("1494", "exact")]
    assert rec.card_numbers("16194-16194", {"16194"}) == [("16194", "exact")]
    assert rec.card_numbers("28486-88", {"28487"}) == [("28487", "range")]
    assert rec.card_numbers("19151-19072", {"19151", "19100"}) == [("19151", "range_unsure")]
    assert rec.card_numbers("16172-19163", {"16172", "17000"}) == [("16172", "range_unsure")]
    assert rec.card_numbers("K 12", {"102"}) == []


def test_card_number_reads_what_the_catalogue_did_not_parse():
    munich = {"series": "munich_linz"}
    assert rec.card_number({**munich, "munich_no": "1494/2"}) == ("1494", "2", "stated")
    assert rec.card_number({**munich, "munich_no": "909", "depot_no": "9/6"}) == ("909", "6", "depot_tail")
    assert rec.card_number({**munich, "munich_no": "272", "munich_sub": "8(Hohenfurth 4/13)", "depot_no": "4/13"}) == ("272", "8", "stated")
    assert rec.card_number({**munich, "munich_no": "419", "munich_sub": "1 Dr Pressler/1"}) == ("419", "1", "stated")
    assert rec.card_number({**munich, "munich_no": "1698", "munich_sub": "1 Aussee 1497/1", "depot_no": "1497/1"}) == ("1698", "1", "stated")
    assert rec.card_number({**munich, "card_number_verbatim": "5655.B,gaden 610"}) == ("5655", None, None)
    assert rec.card_number({**munich, "munich_no": "1698", "card_number_verbatim": "1698/1 Aussee 1497/2",
                            "depot_no": "1497/2"}) == ("1698", "1", "stated")
    assert rec.card_number({**munich, "card_number_verbatim": "927/Grassau 27/7 +)", "depot_no": None}) == ("927", None, None)
    assert rec.card_number({**munich, "card_number_verbatim": "USFA 12/Aussee 9"}) == (None, None, None)
    assert rec.card_number({"series": "err_card_file", "card_number_verbatim": "3041 a u b"}) == (None, None, None)


def test_life_dates_are_not_event_dates():
    text = "Emily Crane Chadbourne (1871\u20131964; born Emily Crane), Chicago"
    assert rec.event_years({"start_year": 1871, "end_year": 1964, "text": text}) == (None, None, "life-dates-removed-1")
    text = "Pierre Matisse (June 13, 1900\u2013Aug. 10, 1989), New York, by June 16, 1931"
    assert rec.event_years({"start_year": 1900, "end_year": 1989, "text": text}) == (1931, 1931, "life-dates-removed-1")
    assert rec.event_years({"start_year": 1920, "end_year": 1925, "text": "Weber, 1920-1925"}) == (1920, 1925, None)
    # A short span in brackets, or a gallery, is a holding.
    assert rec.event_years({"start_year": 1929, "end_year": 1934, "text": "(M. Knoedler & Co., Inc., 1929-1934)"})[:2] == (1929, 1934)
    text = "[Washburn Gallery, New York, c. 1974\u20132006]"
    assert rec.event_years({"start_year": 1974, "end_year": 2006, "text": text})[:2] == (1974, 2006)


def page(title, **fields):
    """A notice page in the shape POP serves: labelled fields, some held in a hidden block."""
    rows = "".join(f'<div><div class="text-black fr-text--bold">{k}</div>'
                   f'<div class="whitespace-pre-line text-wrap">{v}</div></div>' for k, v in fields.items())
    return (f'<html><head><title>{title} - POP - Plateforme Ouverte du Patrimoine</title>'
            f'<script>self.__next_f.push("Munich n° 1")</script></head><body>'
            f'<nav>Munich n° 2</nav><div hidden id="S:4">{rows}</div><template id="P:4"></template></body></html>')


LOST = "<html><head><title>Page non trouvée - POP</title></head></html>"


def test_a_notice_keeps_its_fields_and_leaves_the_page():
    notice = pop_notices.read_notice("MNR00006", page(
        "Paysage", Titre="Paysage avec l&#x27;arbre", **{"Numéro d&#x27;inventaire": "MNR 6",
                                                         "Auteur / exécutant / collecteur": "<a href=\"x\">ANONYME</a>"},
        Dimensions="H. 0,69 ; La. 0,51 m.", Historique="Vendu.\nAu Central Collecting Point de Munich sous le numéro 11242."))
    assert (notice["title"], notice["artist_verbatim"]) == ("Paysage avec l'arbre", "ANONYME")
    assert (notice["inventory_number"], notice["dimensions_verbatim"]) == ("MNR 6", "H. 0,69 ; La. 0,51 m.")
    assert [n["number"] for n in notice["numbers"]] == ["11242"]


def numbers_in(text, field="Historique"):
    return pop_notices.munich_numbers({field: [text]})


DEPOT = "Il est au Central Collecting Point de Munich"


def test_a_number_is_kept_with_its_sentence():
    found = numbers_in(f"Vendu en 1942. {DEPOT} sous le numéro 4812 (2). Puis rendu.")
    assert found == [{"number": "4812", "found_in": "Historique", "pattern": pop_notices.PATTERN_VERSION,
                      "names_depot": True, "sentence_verbatim": f"{DEPOT} sous le numéro 4812 (2)."}]
    assert numbers_in("Munich, 1967, n° 70, repr.", "Bibliographie")[0]["found_in"] == "Bibliographie"
    assert numbers_in("Le Louvre, numéro 12.") == []
    long = "Munich " + "x" * 100 + " numéro 5 " + "y" * 1000
    assert len(numbers_in(long)[0]["sentence_verbatim"]) <= pop_notices.SENTENCE_LIMIT


def test_only_the_depot_makes_a_depot_number():
    assert numbers_in("Vendu par Maria Almas Dietrich, Munich (n° 0247) ;")[0]["names_depot"] is False
    assert numbers_in("Vendu par Almas, Munich (n° 0247), puis au Central Collecting Point de Munich en 1946.")[0][
        "names_depot"] is False
    assert numbers_in("Central Collecting Point de Munich, Linz n° 2250.")[0]["names_depot"] is False
    assert numbers_in("Central Collecting Point de Munich, convoi n° 29.")[0]["names_depot"] is False
    assert numbers_in(f"{DEPOT} le 5 août 1945 où il est enregistré sous le numéro 6721.")[0]["names_depot"] is True
    assert numbers_in(f"{DEPOT} (numéro 11359) ;")[0]["names_depot"] is True
    assert numbers_in(f"{DEPOT} numéro 218/12, les mêmes.")[0]["names_depot"] is True
    point = "Central Collecting Point de Munich"
    for text in (f"{point} en 1946, acheté par Almas de Munich (n° 0247).", f"{point}\nVendu par Almas, n° 247",
                 f"{point} en provenance de Salzbourg, n° 331.", f"{point} dans la caisse n° 45.",
                 f"{point}, Neuschwanstein n° 45.", f"{point} sous les numéros 13431 à 13437.",
                 f"{point} sous les numéros 13431-13437.", f"{point} sous le numéro 1234/1-3."):
        assert not any(n["names_depot"] for n in numbers_in(text)), text


def test_the_reader_takes_no_number_it_would_cut():
    read = lambda text: [n["number"] for n in numbers_in(text)]
    assert read(f"{DEPOT} sous le numéro 41 600.") == ["41600"]
    assert read(f"{DEPOT} sous le numéro 41 600/2.") == ["41600/2"]
    assert read("De Munich, n° 13\u00a0001.") == ["13001"]
    assert read("De Munich, n° 165 1945.") == ["165"]
    assert read("De Munich, n° 218/12 et autres.") == ["218/12"]
    assert read(f"{DEPOT} sous le numéro 41.600") == []
    assert read(f"{DEPOT} sous le numéro 1234567") == []
    assert read(f"{DEPOT}, acheté à Milano 1941.") == []
    assert read(f"{DEPOT}, chez Bruno 12 rue X.") == []


def test_a_plural_gives_every_number():
    read = lambda text: [n["number"] for n in numbers_in(text)]
    assert read(f"{DEPOT} sous les numéros 13431 et 13437 (1).") == ["13431", "13437"]
    assert read(f"{DEPOT} sous les numéros 11, 22 et 33.") == ["11", "22", "33"]
    assert read(f"{DEPOT} sous le n° 1234/1 et 2.") == ["1234/1", "1234/2"]
    assert read(f"{DEPOT} sous le numéro 1234 et 2 tableaux.") == ["1234"]
    assert read(f"{DEPOT} sous les n° 13431 et 13437.") == ["13431", "13437"]
    assert read(f"{DEPOT} sous les numéros 13431 ou 13437.") == ["13431", "13437"]
    assert read(f"{DEPOT} sous les numéros 1234/1 et 1235.") == ["1234/1", "1235"]


def test_no_number_is_built_that_the_text_does_not_write():
    read = lambda text: [n["number"] for n in numbers_in(text)]
    assert read(f"{DEPOT} sous le numéro 218/12 et 3 tableaux.") == ["218/12"]
    assert read(f"{DEPOT}, n° 1234/1, 12 mai 1946.") == ["1234/1"]
    assert read(f"{DEPOT}, n° 1234/1, 1946.") == ["1234/1"]
    assert all(n["names_depot"] for n in numbers_in(f"{DEPOT} sous les numéros 13431 et 13437 (1)."))


def test_a_labelled_line_gives_the_depot_number():
    field = "Autres numéros"
    read = lambda text: [(n["number"], n["names_depot"]) for n in numbers_in(text, field)]
    assert read("11233 : numéro du Central Collecting Point de Munich.") == [("11233", True)]
    assert read("11242\u00a0: numéro Central Collecting Point de Munich.") == [("11242", True)]
    assert read("6721\u00a0: Central Collecting Point de Munich.") == [("6721", True)]
    assert read("11140/1 : numéro du Central Collecting Point de Munich. ") == [("11140/1", True)]
    assert read("4978 et 4979 : numéros du Central Collecting Point de Munich.") == [("4978", True), ("4979", True)]
    assert read("2412 : numéro du Central Collecting Point de Baden-Baden.") == []
    assert read("2134 : numéro du musée de Linz.") == []
    assert read("11140/1 et 2 : numéros du Central Collecting Point de Munich.") == [("11140/1", True), ("11140/2", True)]
    assert read("13431/13437 : numéros du Central Collecting Point de Munich.") == [("13431", True), ("13437", True)]
    assert read("13431 / 13437 : numéros du Central Collecting Point de Munich.") == [("13431", True), ("13437", True)]
    assert read("1234 ou 1235 : numéros du Central Collecting Point de Munich.") == [("1234", True), ("1235", True)]
    blank = numbers_in("2838 : Linz.\n\n11242 : numéro du Central Collecting Point de Munich.", field)
    assert blank[0]["sentence_verbatim"] == "11242 : numéro du Central Collecting Point de Munich."
    assert numbers_in("11242\n: numéro du Central Collecting Point de Munich.", field) == []
    text = "RM 898 : Collection de Hermann Goering.\n1671 : numéro de Berchtesgaden.\n6721 : Central Collecting Point de Munich."
    found = numbers_in(text, field)
    assert [n["number"] for n in found] == ["6721"]
    assert found[0]["pattern"] == pop_notices.LABELLED_VERSION
    assert found[0]["sentence_verbatim"] == "6721 : Central Collecting Point de Munich."


def test_a_number_read_twice_keeps_its_depot_hit():
    found = pop_notices.munich_numbers({
        "Historique": ["Vendu à Munich, n° 4815 ;"],
        "Autres numéros": ["4815 : numéro du Central Collecting Point de Munich."]})
    assert [(n["number"], n["names_depot"], n["found_in"]) for n in found] == [("4815", True, "Autres numéros")]


def test_a_cut_off_file_gives_its_rows_and_counts_the_cut():
    whole = gzip.compress("".join(json.dumps({"ref": f"R{i}", "pad": "x" * 9000 + str(i * i)}) + "\n"
                                  for i in range(200)).encode("utf-8"))
    counts = collections.Counter()
    rows = list(pop_notices.read_lines(whole[:len(whole) // 2], counts, "pages"))
    assert 0 < len(rows) < 200 and rows[0]["ref"] == "R0" and counts["pages_file_cut_short"] == 1
    counts = collections.Counter()
    assert len(list(pop_notices.read_lines(whole, counts, "pages"))) == 200 and not counts


def write(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r) + "\n" for r in rows)
    if path.suffix == ".gz":
        with gzip.open(path, "wt", encoding="utf-8") as handle:
            handle.write(text)
    else:
        path.write_text(text, encoding="utf-8")


def world(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "data"
    s = root / "laptop" / "sources-mosaic"
    wd = "http://www.wikidata.org/entity/"
    write(root / "records" / "wikidata_rows.jsonl.gz", [
        {"item": wd + "Q1", "label": "Landschaft", "type": wd + "Q3305213", "creator": wd + "Q9", "munich": "100/2",
         "height": "60", "width": "0.8", "image": "http://commons.wikimedia.org/wiki/Special:FilePath/A%20B.jpg"},
        {"item": wd + "Q1", "label": "Landscape", "munich": "100/2", "creator": wd + "Q4233718", "type": wd + "Q5"},
        {"item": wd + "Q1", "label": "Landscape", "munich": "100/2", "creator": wd + "Q8"},
        {"item": wd + "Q2", "label": "no number"},
        {"item": wd + "Q3", "label": "Marine", "munich": "4337", "mnr": "MNR00001"},
        {"item": wd + "Q3", "label": "Marine", "munich": "4337", "mnr": "mnr 00009"},
        {"item": wd + "Q4", "label": "Sans numero", "mnr": "MNR00002"}])
    write(root / "records" / "pop_notices.jsonl.gz", [
        {"ref": "MNR00001", "kind": "mnr", "html": page("Marine", Titre="Marine", Dimensions="H. 1 m.",
                                                        Historique="Au Central Collecting Point de Munich sous le numéro 4337.")},
        {"ref": "MNR00001", "kind": "mnr", "html": page("Marine", Titre="Marine again")},
        {"ref": "MNR00002", "kind": "mnr", "html": page("Lac", Titre="Lac", Historique="x" * 5000)},
        {"ref": "MNR00003", "kind": "mnr", "html": LOST}])
    write(root / "records" / "pop_jdp.jsonl.gz", [{"ref": "JDP-0001", "kind": "jdp", "html": page("Vase", Titre="Vase")}])
    write(root / "match" / "run2" / "confirmed_links.json", [])
    (root / "match" / "run2" / "confirmed_links.json").write_text(json.dumps([
        {"q": "Q1", "number": ["100/2"], "front": "nara/f.jpg", "back": "nara/b.jpg", "score": 0.9, "read": ["100/2"],
         "from": "card3", "group": "above"},
        {"q": "Q1", "number": ["555"], "front": "nara/f.jpg", "back": "nara/b.jpg", "score": 0.9, "read": ["555"],
         "from": "card3", "group": "below"},
        {"q": "Q1", "number": ["100/2"], "front": "nara/f.jpg", "back": "nara/b.jpg", "score": 0.8, "read": ["100/2"],
         "from": "card2", "group": "above"}]), encoding="utf-8")
    write(root / "records" / "smk_paintings.jsonl.gz", [])
    write(root / "records" / "rijks_paintings.jsonl.gz", [])
    (root / "records" / "base-joconde.csv").write_text("Reference|Domaine\n", encoding="utf-8")
    (root / "records" / "rbs" / "text").mkdir(parents=True)
    for volume in rec.rbs_entries.VOLUMES:
        (root / "records" / "rbs" / "text" / f"{volume.name}.txt").write_text("\n\f[page 1]\n", encoding="utf-8")
    (root / "records" / "nk_wo2" / "oai_edm").mkdir(parents=True)
    (root / "records" / "nk_wo2" / "oai_edm" / "page00000.xml.gz").write_bytes(
        gzip.compress(b'<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><ListRecords/></OAI-PMH>'))
    write(root / "records" / "commons_licences.jsonl", [{"file": "A B.jpg", "licence": {"LicenseShortName": "PD"}}])
    write(root / "manifests" / "commons.jsonl", [{"id": "commons:A B.jpg", "url": "u", "out": "commons/A_B.jpg"}])
    write(root / "manifests" / "nara_munich_linz.jsonl", [{"id": "nara:5:6", "url": "u", "out": "nara/5.jpg"}])
    write(root / "manifests" / "museum_nga.jsonl", [{"id": "nga:7", "url": "u", "out": "m/7.jpg", "rights": "cc0"}])
    write(s / "nara" / "cards" / "cards.jsonl", [
        {"naid": 5, "series": "munich_linz", "munich_no": "100", "depot_no": "9/2", "classification_key": "painting",
         "title_verbatim": "t", "images": [{"object_id": "6", "extracted_text": "Measurements: 59 x 81 Weight:"}]},
        {"naid": 8, "series": "munich_linz", "munich_no": "777", "images": []},
        {"naid": 9, "series": "err_card_file", "munich_no": None, "images": []},
        {"naid": 10, "series": "munich_linz", "munich_no": None, "card_number_verbatim": "USFA 1/Aussee 2", "images": []}])
    museum = [
        {"subtype": "museum_object", "attrs": {"object_id": "7", "institution": "NGA", "title": "T", "end_year": 1600,
                                               "acquisition_year": 1950, "artist_names": ["X"], "height_cm": 10.0}},
        {"subtype": "museum_object", "attrs": {"object_id": "8", "institution": "NGA", "title": "New", "end_year": 1990}},
        {"subtype": "provenance_event", "attrs": {"object_id": "7", "sequence": 1, "text": "Knoedler, 1920",
                                                  "names_knoedler": True, "start_year": 1920, "end_year": 1920,
                                                  "uncertain": False}},
        {"subtype": "provenance_event", "attrs": {"object_id": "7", "sequence": 1, "text": "repeat"}}]
    for m in rec.MUSEUMS:
        write(s / "out" / "records" / f"museum_{m}.jsonl", museum if m == "nga" else [])
    write(s / "out" / "records" / "knoedler.jsonl", [
        {"subtype": "stock_book_entry", "attrs": {"pi_record_no": "K-1", "dealer": "K", "entry_date_year": "1919",
                                                  "sale_date_year": "1921", "price_amount_verbatim": "10",
                                                  "price_currency": "dollars"}}])
    write(s / "out" / "records" / "goupil.jsonl", [])
    write(s / "out" / "records" / "sales_d1930_1945.jsonl", [])
    write(s / "out" / "reference" / "stock_citation_pairs.jsonl", [
        {"museum": "nga", "museum_object_key": "7", "status": "artist_agrees", "entry_count": 1,
         "entry_keys": ["K-1"], "cited_text": "stock book, no. 1"},
        {"museum": "nga", "museum_object_key": "7", "status": "artist_agrees", "entry_count": 1,
         "entry_keys": ["K-1"], "cited_text": "the same entry again"},
        {"museum": "nga", "museum_object_key": "7", "status": "no_entry", "entry_count": 0, "entry_keys": []}])
    for name in ("commons/A_B.jpg", "m/7.jpg", "nara/f.jpg"):  # nara/5.jpg and nara/b.jpg are not held
        (root / "images" / name).parent.mkdir(parents=True, exist_ok=True)
        (root / "images" / name).write_bytes(b"x")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"items": {"Q9": ["Hans Thoma"]}, "asked": 1, "failed_batches": 0}), encoding="utf-8")
    units = tmp_path / "units.json"
    units.write_text(json.dumps({"failed_batches": 0, "asked": 1, "items": {"Q1": {
        "height": [["+60", "Q174728"], ["+24", "Q218593"], ["+9", "Q712226"], ["+1.5", "Q174728"]], "width": [["+0.8", "Q11573"]]}}}),
        encoding="utf-8")
    return root, labels, units


def test_records_to_items(tmp_path):
    root, labels, units = world(tmp_path)
    reading = rec.read_all(root, labels, units)
    versions, counts = reading.versions, reading.counts
    new = ("ownership_record", "ownership_cards", "dealer_mention", "names_on", "names_held", "rbs_", "loss_", "portal_", "doc_")
    counts = collections.Counter({k: v for k, v in counts.items() if not k.startswith(new)})
    assert counts == collections.Counter(
        wikidata_rows=7, wikidata_rows_no_munich_number=2, stated_number=2, numbers_stated=2,
        creators_anonymous=1, creators_without_label=1, size_values_refused_unit=1, size_values_converted=2,
        size_values_refused_too_small=1, size_items_asked=1, size_items_answered=1,
        creator_items_asked=1, creator_items_answered=1,
        cards_read=4, cards_joined=1, cards_number_outside_slice=1, cards_other_series_no_number=1,
        cards_munich_usfa_number_only=1, property_card=1, property_card_exact=1, property_card_with_size=1,
        images_held=2, images_listed_not_held=1, museum_rows_read=4, museum_painting=1,
        paintings_left_out_made_later_or_undated=1, ownership_event=1, events_left_out_repeated_sequence=1,
        ledger_entry=1, citations_read=3, citations_left_out_no_entry=1, citations_left_out_cited_again=1,
        knoedler_rows_read=1, cards_number_recovered=0, numbers_with_no_card_read=1,
        mnr_records_with_a_stated_number=2, mnr_records_stated_with_no_notice_read=1,
        mnr_pages_read=4, mnr_pages_not_found=1, mnr_pages_repeated=1, jdp_pages_read=1,
        french_notice=3, french_notice_mnr=2, french_notice_jdp=1, notice_number=1, notices_with_a_number=1,
        notices_provenance_cut=1, mnr_statement=1, photo_links_read=3, photo_link=1,
        photo_links_left_out_repeated=1,
        photo_links_left_out_number_not_stated=1, photo_link_images_held=1, photo_link_images_not_held=1)
    assert counts["cards_read"] == sum(counts[k] for k in (
        "cards_joined", "cards_number_outside_slice", "cards_other_series_no_number",
        "cards_munich_usfa_number_only", "cards_munich_mar_number_only", "cards_munich_number_unread",
        "cards_munich_photos_no_number"))
    assert counts["citations_read"] == counts["ledger_entry"] + sum(
        v for k, v in counts.items() if k.startswith("citations_left_out_"))
    assert set(reading.hashes) == {k for k, _ in rec.Sources(root, labels, units).files()}
    versions = [v for v in versions if v.family not in ("read_summary", "ownership", "loss-check")]
    summary = [v for v in reading.versions if v.family == "read_summary"][0]
    assert summary.values[0].payload["cards_read"] == 4
    assert {v.family for v in versions} == {
        "wikidata:Q1:100/2", "wikidata:Q3:4337", "card:5", "catalogue:7", "ledger:K-1", "pop:MNR00001",
        "pop:MNR00002", "pop:JDP-0001", "photo-link:Q1:100/2"}
    assert len({(v.entity, v.family) for v in versions}) == len(versions)
    by_family = {v.family: v for v in versions}
    assert by_family["card:5"].entity == by_family["wikidata:Q1:100/2"].entity == "munich:100"
    assert by_family["ledger:K-1"].entity == by_family["catalogue:7"].entity == "museum:nga:7"
    pack = parse_pack(yaml.safe_load((_paths.ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8")))
    items = extract(pack, versions, {}).items
    by_term = {i.term: i.values for i in items if i.values.get("qid") != "Q3" and i.values.get("ref") != "MNR00002"
               and i.values.get("collection") != "jdp"}
    statement = by_term["stated_number"]
    assert statement["number_verbatim"] == "100/2" and statement["object_type"] == "painting"
    assert json.loads(statement["titles_verbatim"]) == ["Landschaft", "Landscape"]
    assert json.loads(statement["creator_name"]) == ["Hans Thoma"]
    assert (statement["image_path"], statement["image_licence"]) == ("commons/A_B.jpg", "PD")
    assert json.loads(statement["heights_cm"]) == ["60", "60.96"] and json.loads(statement["widths_cm"]) == ["80"]
    assert json.loads(statement["creator_qids"]) == ["Q9", "Q8"]
    assert json.loads(statement["object_types"]) == ["Q3305213", "Q5"] and statement["object_type"] == "painting"
    card = by_term["property_card"]
    assert (card["height_cm"], card["width_cm"]) == ("59", "81")
    assert card["sub_number"] == "2" and card["sub_basis"] == "depot_tail" and card["match_kind"] == "exact"
    assert json.loads(card["image_paths"]) == [] and "image_licence" not in card
    assert by_term["museum_painting"]["image_licence"] == "cc0"
    assert by_term["ledger_entry"]["entry_year"] == 1919
    notices = {i.values["ref"]: i for i in items if i.term == "french_notice"}
    assert {k: v.values["collection"] for k, v in notices.items()} == {
        "MNR00001": "mnr", "MNR00002": "mnr", "JDP-0001": "jdp"}
    assert notices["MNR00001"].values["dimensions_verbatim"] == "H. 1 m."
    assert len(notices["MNR00002"].values["provenance_verbatim"]) == rec.PROVENANCE_LIMIT
    number = [i for i in items if i.term == "notice_number"]
    assert [i.values["number"] for i in number] == ["4337"] and number[0].values["names_depot"] is True
    assert number[0].entity == "notice:MNR00001" and "numéro 4337" in number[0].values["sentence_verbatim"]
    told = [i for i in items if i.term == "mnr_statement"]
    assert [(i.entity, i.values["number_verbatim"]) for i in told] == [("notice:MNR00001", "4337")]
    link = [i for i in items if i.term == "photo_link"][0]
    assert link.entity == "munich:100" and link.values["label"] == rec.PHOTO_LINK_LABEL
    held = [v for v in versions if v.family == "photo-link:Q1:100/2"][0]
    assert rec.PHOTO_LINK_LABEL in held.title
    assert (link.values["front_path"], "back_path" in link.values) == ("nara/f.jpg", False)
    assert link.values["image_licence"] == rec.NARA_RIGHTS and link.values["score_group"] == "above"


def test_no_photo_link_or_extraction_goes_without_its_warning():
    pack = parse_pack(yaml.safe_load((_paths.ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8")))
    terms = {t.name: t for t in pack.terms}
    required = lambda term: {a.name for a in terms[term].attributes if a.required}
    assert "label" in required("photo_link") and "sentence_verbatim" in required("notice_number")
    assert "no person checked" in rec.PHOTO_LINK_LABEL and "not an automatic match" in terms["photo_link"].definition


def test_indexed_item_facts_match_the_base_class(tmp_path):
    from okg.substrate.concord.packs import ItemFacts
    from provenance_sources.adapters import IndexedItemFacts, load_pack

    root, labels, units = world(tmp_path)
    reading = rec.read_all(root, labels, units)
    pack = load_pack(_paths.ROOT / "packs" / "wartime_provenance.yaml")
    found = extract(pack, reading.versions, {})
    base = list(ItemFacts("provenance", pack, found.items, found.versions).facts())
    indexed = list(IndexedItemFacts("provenance", pack, found.items, found.versions).facts())
    assert base == indexed


def test_indexed_item_facts_match_on_a_family_of_two_versions():
    from dataclasses import replace

    from okg.substrate.concord.packs import ItemFacts
    from provenance_sources.adapters import IndexedItemFacts, load_pack

    pack = load_pack(_paths.ROOT / "packs" / "wartime_provenance.yaml")
    one = rec._version("munich:1", "f", "2026-01-01T00:00:00Z", "t", "stated_number", [
        ("item", "stated_number", {"qid": "Q1", "number_verbatim": "1", "title": "Old"})])
    two = replace(rec._version("munich:1", "f", "2026-02-01T00:00:00Z", "t", "stated_number", [
        ("item", "stated_number", {"qid": "Q1", "number_verbatim": "1", "title": "New"})]), version="f2")
    found = extract(pack, [one, two], {})
    items = [replace(i, version=v.version) for i, v in zip(found.items, [one, two])]
    assert list(ItemFacts("p", pack, items, found.versions).facts()) == list(
        IndexedItemFacts("p", pack, items, found.versions).facts())
    facts = IndexedItemFacts("p", pack, items, found.versions)
    assert facts._previous_version(found.versions[1]) == found.versions[0]


def test_adapters_read_once_and_report_the_token_of_what_they_read(tmp_path):
    from provenance_sources import adapters

    root, labels, units = world(tmp_path)
    snapshot = tmp_path / "snapshot.json.gz"
    pack_path = _paths.ROOT / "packs" / "wartime_provenance.yaml"
    records = adapters.ProvenanceRecords(deployment="provenance", data_root=root, creator_labels=labels,
                                         size_units=units, snapshot=snapshot)
    run = records.run("r", mode="scope_complete")
    assert run.completed_scope and run.applied_token_authority == "exact" and run.applied_raw_token
    assert records.counts["stated_number"] == 2
    # The items come from the snapshot: changing a source file after the read changes nothing.
    items = adapters.ProvenanceItems(deployment="provenance", snapshot=snapshot, pack_path=pack_path)
    first = items.run("r", mode="scope_complete")
    (root / "images" / "m/7.jpg").unlink()
    (root / "records" / "commons_licences.jsonl").write_text("", encoding="utf-8")
    again = adapters.ProvenanceItems(deployment="provenance", snapshot=snapshot, pack_path=pack_path).run(
        "r", mode="scope_complete")
    assert first.completed_scope and len(first.facts) > 4 and first.applied_raw_token == again.applied_raw_token
    assert [f.attrs for f in first.facts if hasattr(f, "attrs")] == [f.attrs for f in again.facts if hasattr(f, "attrs")]
    (root / "manifests" / "museum_nga.jsonl").write_text("", encoding="utf-8")
    changed = adapters.ProvenanceRecords(deployment="provenance", data_root=root, creator_labels=labels,
                                         size_units=units, snapshot=tmp_path / "other.json.gz").run("r", mode="scope_complete")
    assert changed.applied_raw_token != run.applied_raw_token


def test_snapshot_round_trip_keeps_the_versions(tmp_path):
    root, labels, units = world(tmp_path)
    reading = rec.read_all(root, labels, units)
    path = tmp_path / "s.json.gz"
    rec.save_snapshot(reading, path)
    loaded = rec.load_snapshot(path.read_bytes())
    shape = lambda v: (v.entity, v.family, v.version, v.issued_at, v.doc_kind, v.title, list(v.blocks), list(v.values))
    assert [shape(v) for v in loaded] == [shape(v) for v in reading.versions]


def test_wikidata_fetch_builds_and_reads():
    from provenance_sources import wikidata_fetch as wf

    assert "wd:Q1 wd:Q2" in wf.units_query(["Q1", "Q2"]) and "P2048" in wf.units_query(["Q1"])
    assert "DeprecatedRank" in wf.units_query(["Q1"])
    assert "rdfs:label" in wf.labels_query(["Q1"])
    out = {}
    wf.add_units(out, [{"i": {"value": "x/Q1"}, "p": {"value": "height"}, "a": {"value": "+60"}, "u": {"value": "x/Q174728"}}])
    assert out == {"Q1": {"height": [["+60", "Q174728"]]}}
    names = {}
    wf.add_labels(names, [{"c": {"value": "x/Q9"}, "l": {"value": "Hans"}}, {"c": {"value": "x/Q9"}, "l": {"value": "Hans"}}])
    assert names == {"Q9": ["Hans"]}
