"""SMK, Rijksmuseum and Joconde rows become museum records. What is blank stays blank, and what
cannot be read stays blank and is counted."""
import collections
import json
from pathlib import Path

import pytest

from tests import _paths
from tests.test_records import world, write

from okg.substrate.concord.packs import extract, parse_pack  # noqa: E402
from provenance_checks.war_gap import war_gap  # noqa: E402
from provenance_sources import museum_records as mr, records as rec  # noqa: E402
import yaml  # noqa: E402

AAT = "http://vocab.getty.edu/aat/"
EN, NL = AAT + "300388277", AAT + "300388256"
COUNTS = collections.Counter


def size(text):
    counts = COUNTS()
    out = mr.joconde_size(text, counts)
    return (out["height_cm"], out["width_cm"], out["size_basis"]), {k for k, v in counts.items() if v}


def test_joconde_sizes_read_the_painting_and_not_its_frame():
    assert size("H. 54 cm ; l. 65 cm (sans cadre) ; H. 61 cm ; l. 75 cm (avec cadre)")[0] == ("54", "65", mr.CM_STATED)
    assert size("Hauteur en cm 60 ; Largeur en cm 73 ; Hauteur avec cadre en cm 75,5 ; Largeur avec cadre en cm 88")[0] == (
        "60", "73", mr.CM_STATED)
    assert size("H x L en cm sans cadre 32 x 21,5 ; H x L x E en cm avec cadre 47,3 x 37,1 x 4,6")[0] == ("32", "21.5", mr.CM_STATED)
    assert size("14,5 × 23 cm")[0] == ("14.5", "23", mr.CM_STATED)
    assert size("Hauteur x Largeur : 80 x 60 cm")[0] == ("80", "60", mr.CM_STATED)
    assert size("h 46 ; l 38")[0] == ("46", "38", mr.UNSTATED)
    assert size("hauteur en cm 46 ; largeur en cm 38")[0] == ("46", "38", mr.CM_STATED)


def test_joconde_sizes_convert_only_a_stated_unit():
    assert size("Hauteur en mm 600 ; Largeur en mm 810")[0] == ("60", "81", mr.CONVERTED)
    assert size("Hauteur en m 1,2 ; Largeur en m 0,9")[0] == ("120", "90", mr.CONVERTED)
    assert size("H. 1,20 ; l. 0,9 m")[0] == ("120", "90", mr.CONVERTED)
    assert size("en mètres : L. 1,20 ; H. 0,9")[0] == ("90", "120", mr.CONVERTED)
    assert size("81 H ; 65 L")[0] == ("81", "65", mr.UNSTATED)
    assert size("H. 81, l. 65")[0] == ("81", "65", mr.UNSTATED)


def test_joconde_sizes_refuse_and_count_what_they_cannot_place():
    blank = (None, None, None)
    assert size("") == (blank, {"joconde_size_blank"})
    assert size("Dimensions inconnues") == (blank, {"joconde_size_unread"})
    assert size("H. 60cm, L. 50.5cm ; H. 68.8cm, L. 59.3cm") == (blank, {"joconde_size_several"})
    assert size("H. 61 cm ; l. 75 cm (avec cadre)") == (blank, {"joconde_size_only_framed"})
    assert size("Hauteur avec cadre en cm 95 ; Largeur avec cadre en cm 80") == (blank, {"joconde_size_only_framed"})
    assert size("D. 40 cm") == (blank, {"joconde_size_diameter_only"})
    assert size("H. 30 pouces ; l. 20 pouces") == (blank, {"joconde_size_other_unit"})
    assert size("Hauteur 1.2 ; Largeur 0.9") == (blank, {"joconde_size_no_unit_out_of_range"})


def acquired(text):
    counts = COUNTS()
    return mr.joconde_acquired(text, counts), {k for k, v in counts.items() if v}


def test_joconde_acquisition_prefers_the_acquisition_and_refuses_a_span():
    assert acquired("1896 acquis ; 1900 entrée matérielle")[0] == 1896
    assert acquired("1886 ; 1897 Entrée matérielle")[0] == 1886
    assert acquired("1945 entrée matérielle") == (1945, {"joconde_acquisition_read_entry"})
    assert acquired("1958 Inscrit sur inventaire") == (1958, {"joconde_acquisition_read_inventory"})
    assert acquired("1958 inscrit à l'inventaire")[0] == 1958
    assert acquired("12/12/1977 date d'acquisition")[0] == 1977
    assert acquired("1971.02.16 (CP)")[0] == 1971
    assert acquired("1987/12")[0] == 1987
    assert acquired("Avant 1896")[0] == 1896
    assert acquired("2011/05/03 acquis ; 2011/06/01 affecté")[0] == 2011
    assert acquired("") == (None, {"joconde_acquisition_blank"})
    assert acquired("date d'acquisition inconnue") == (None, {"joconde_acquisition_stated_unknown"})
    for text in ("entre 1854 et 1875", "1819 ; 1843", "1850 ou 1851", "1880/90"):
        assert acquired(text) == (None, {"joconde_acquisition_span"}), text
    assert acquired("après 1930") == (None, {"joconde_acquisition_after_a_year"})
    assert acquired("acquis") == (None, {"joconde_acquisition_unread"})


def made(year, period):
    return mr.joconde_made(year, period, COUNTS())


def test_joconde_making_date_is_the_latest_year_given():
    assert made("1880 vers", "4e quart 19e siècle") == 1880
    assert made("1712-1714", "") == 1714
    assert made("1880-85", "") == 1885
    assert made("1889/04/12", "") == 1889
    assert made("1445 Vers,1450 Vers", "") == 1450
    assert made("", "19e siècle") == 1900
    assert made("", "4e quart 19e siècle;1er quart 20e siècle") == 1925
    assert made("", "1ère moitié du 17e siècle") == 1650
    assert made("", "17e siècle (2e moitié)") == 1700
    assert made("s.d.", "2e quart 20e siècle") == 1950
    assert made("s.d.", "") is None
    assert made("", "") is None
    assert made("", "1er siècle av JC") is None
    assert made("", "19e siècle;début") is None


def test_a_step_reads_only_its_own_dates():
    step = mr.read_step(1, "sale, Cremer (1813-85), Amsterdam, 26 October 1886, no. 1887, fl. 1890")
    assert (step["start_year"], step["end_year"]) == (1886, 1886)
    assert mr.read_step(1, "købt for 1250£")["start_year"] is None
    assert mr.read_step(1, "1780rne: i Palazzo Caregha")["date_qualifier"] == "decade"
    assert mr.read_step(1, "his collection, by 1928")["date_qualifier"] == "by"
    assert mr.read_step(1, "Don à la Société, entre 1924 et 1940")["uncertain"] is True
    assert mr.read_step(1, "? sale, Paris, 1806")["uncertain"] is True
    assert mr.read_step(1, "muligvis solgt 1756")["uncertain"] is True
    assert mr.read_step(1, "Redon Odilon (1916)")["start_year"] is None
    assert mr.read_step(1, "Redon Odilon (1916)", paren_years=True)["start_year"] == 1916


def smk_row(**fields):
    return {"object_number": "KMS1", "titles": [{"title": "Tidligere", "type": "tidligere titel"},
                                                {"title": "Skov", "type": "museumstitel"}],
            "artist": ["Mogens Ballin"], "production_date": [{"end": "1892-12-31T00:00:00.000Z", "period": "1891-1892"}],
            **fields}


def test_smk_leaves_out_the_location_history():
    counts = COUNTS()
    note = "- 1933: hos Mr. Duits, London.\r\n- Købt af museet 1950\r\n\r\nPlaceringshistorie: \n- 1969, 29. jul.: Sølvgade"
    attrs, events = mr.read_smk(smk_row(object_history_note=[note, "PLaceringshistorie:\r\n- 1940: Kronborg"]), counts)
    assert attrs["provenance_text"] == "- 1933: hos Mr. Duits, London.\r\n- Købt af museet 1950"
    assert [(e["start_year"], e["text"]) for e in events] == [(1933, "1933: hos Mr. Duits, London."), (1950, "Købt af museet 1950")]
    assert events[0]["party_role"] == "owner" and attrs["title"] == "Skov" and attrs["end_year"] == 1892
    assert counts["smk_location_history_left_out"] == 2


def smk_size(rows):
    counts = COUNTS()
    out = mr.smk_size(rows, counts)
    return (out["height_cm"], out["width_cm"], out["size_basis"]), {k for k, v in counts.items() if v}


def test_smk_size_is_the_net_size():
    net = [{"part": "Brutto", "type": "højde", "unit": "centimeter", "value": "70"},
           {"part": "Netto", "type": "højde", "unit": "centimeter", "value": "58"},
           {"part": "Netto", "type": "bredde", "unit": "centimeter", "value": "52.5"}]
    assert smk_size(net)[0] == ("58", "52.5", mr.CM_STATED)
    no_unit = [{"part": "Netto", "type": "højde", "value": "39.5"},
               {"part": "Netto", "type": "bredde", "unit": "centimeter", "value": "34"}]
    assert smk_size(no_unit)[0] == ("39.5", "34", mr.UNSTATED)
    sheet = [{"part": "bladmaal", "type": "højde", "unit": "millimeter", "value": "450"},
             {"part": "bladmaal", "type": "bredde", "unit": "millimeter", "value": "550"}]
    assert smk_size(sheet)[0] == ("45", "55", mr.CONVERTED)
    assert smk_size(net[:1]) == ((None, None, None), {"smk_size_only_framed"})
    assert smk_size([]) == ((None, None, None), {"smk_size_blank"})


def test_smk_acquisition_span_and_deposit_give_no_year():
    def year(**fields):
        counts = COUNTS()
        return mr.smk_acquired({"object_number": "KMS1", **fields}, counts)[0], {k for k, v in counts.items() if v}
    assert year(acquisition_date="1763-01-01T00:00:00Z", acquisition_date_precision="1763-12-31")[0] == 1763
    assert year(acquisition_date="1725-01-01T00:00:00Z", acquisition_date_precision="1824-12-31") == (None, {"smk_acquisition_span"})
    assert year(acquisition_date="1718-01-01T00:00:00Z", acquisition_date_precision="Erhvervet før 1718/Acquired before 1718")[0] == 1718
    assert year(acquisition_date=None) == (None, {"smk_acquisition_blank"})
    assert mr.smk_acquired({"object_number": "DEP15", "acquisition_date": "1922-01-01T00:00:00Z"}, COUNTS())[0] is None


def label(text, language=EN, kind=None):
    node = {"content": text, "language": [{"id": language}]}
    return node | {"classified_as": [{"id": AAT + kind}]} if kind else node


def side(name, value, part=None, unit="300379098"):
    row = {"classified_as": [{"notation": [{"@language": "en", "@value": name}]}], "unit": {"id": AAT + unit}, "value": value}
    return row | {"identified_by": [{"content": part}]} if part else row


def rijks_row(provenance=None, credit=None, classes=("painting",), dimension=()):
    notes = [label("height 39.5 cm x width 43.5 cm", EN, mr._NOTE_SIZE)]
    notes += [label(provenance, EN, mr._NOTE_PROVENANCE)] if provenance else []
    notes += [label(credit, EN, mr._NOTE_CREDIT)] if credit else []
    return {"record": {
        "id": "https://id.rijksmuseum.nl/2001", "referred_to_by": notes,
        "classified_as": [{"notation": [{"@language": "en", "@value": c}]} for c in classes],
        "identified_by": [{"type": "Identifier", "content": "SK-A-1", "classified_as": [{"id": AAT + "300312355"}]},
                          {"type": "Name", "content": "Zee", "language": [{"id": NL}], "classified_as": [{"id": AAT + mr._NAME_PRIMARY}]},
                          {"type": "Name", "content": "Sea", "language": [{"id": EN}], "classified_as": [{"id": AAT + mr._NAME_PRIMARY}]}],
        "produced_by": {"timespan": {"end_of_the_end": "1805-12-31T23:59:59Z", "identified_by": [
            {"content": "c. 1805", "language": [{"id": EN}]}]},
            "part": [{"referred_to_by": [label("workshop of Rembrandt van Rijn", EN, mr._NOTE_MAKER),
                                         label("werkplaats van Rembrandt", NL, mr._NOTE_MAKER)]}]},
        "dimension": list(dimension)}}


def test_rijks_steps_lose_markup_and_footnotes_and_keep_gaps():
    text = mr.rijks_plain("<p>…; sale, X; Y, Paris (<em>sqq.</em>), 1806;{Note; with 1900.} ‘one; two’, 1810</p><p>to the museum, 1920</p>")
    assert mr.rijks_steps(text) == ["…", "sale, X", "Y, Paris (sqq.), 1806", "‘one; two’, 1810", "to the museum, 1920"]
    assert mr.rijks_steps("**For both this and its pendant**; collection X") == ["collection X"]


def test_rijks_record_reads_size_makers_and_acquisition():
    counts = COUNTS()
    dimension = [side("height", "64.5", "buitenmaat"), side("height", "39.5"), side("width", "68", "lijst"), side("width", "43.5")]
    attrs, events = mr.read_rijks(rijks_row("…; from the dealer X, fl. 60, to the museum, 1960", dimension=dimension), counts)
    assert (attrs["height_cm"], attrs["width_cm"], attrs["size_basis"]) == ("39.5", "43.5", mr.CM_STATED)
    assert attrs["artist_names"] == ["workshop of Rembrandt van Rijn"]
    assert (attrs["title"], attrs["accession_number"], attrs["object_id"]) == ("Sea", "SK-A-1", "2001")
    assert (attrs["acquisition_year"], attrs["end_year"], attrs["made_verbatim"]) == (1960, 1805, "c. 1805")
    assert [e["text"] for e in events] == ["…", "from the dealer X, fl. 60, to the museum, 1960"]


def test_rijks_framed_or_several_sizes_stay_blank():
    counts = COUNTS()
    framed = [side("height", "64.5", "lijst"), side("width", "68", "lijst")]
    assert mr.read_rijks(rijks_row(dimension=framed), counts)[0]["height_cm"] is None
    several = [side("height", "10", "drager"), side("height", "20", "drager"), side("width", "30", "drager")]
    assert mr.read_rijks(rijks_row(dimension=several), counts)[0]["height_cm"] is None
    assert counts["rijks_size_only_framed"] == counts["rijks_size_several"] == 1
    assert mr.read_rijks(rijks_row(dimension=[side("height", "600", None, "300379097"), side("width", "400", None, "300379097")]),
                         counts)[0]["height_cm"] == "60"


def test_rijks_a_loan_is_not_an_acquisition():
    counts = COUNTS()
    on_loan = "from whom on loan to the museum, 1972"
    assert mr.read_rijks(rijks_row(on_loan, "On loan from the City"), counts)[0]["acquisition_year"] is None
    assert mr.read_rijks(rijks_row(on_loan), counts)[0]["acquisition_year"] is None
    assert counts["rijks_acquisition_on_loan"] == counts["rijks_acquisition_not_stated"] == 1
    chain = "on loan from X to the museum, 1919;{Note.} by whom bequeathed to the museum, 1944; on loan to the Huis, Delft, since 1960"
    assert mr.read_rijks(rijks_row(chain), counts)[0]["acquisition_year"] == 1944
    usufruct = "donated to the museum, 1981, but kept in usufruct; transferred to the museum, 1996"
    assert mr.read_rijks(rijks_row(usufruct), counts)[0]["acquisition_year"] == 1996
    assert mr.read_rijks(rijks_row("sale, Paris, 12 April 1888, no. 153, fl. 195, to the museum"), counts)[0]["acquisition_year"] == 1888


def test_rijks_keeps_paintings_only():
    counts = COUNTS()
    assert mr.read_rijks(rijks_row(classes=("harpsichord",)), counts) is None
    assert mr.read_rijks(rijks_row(classes=("miniature (painting)",)), counts) is not None
    assert counts["rijks_left_out_not_a_painting"] == 1


HEADER = ("Reference|Domaine|Denomination|Auteur|Titre|Mesures|Date_d_acquisition|Millesime_de_creation|"
          "Periode_de_creation|Ancienne_appartenance|Historique|Numero_inventaire|Nom_officiel_musee|Ville|"
          "Lieu_de_depot|Date_de_depot\n")


def row(*fields):
    fields = (*fields, "", "")[:16]
    return "|".join('"' + f.replace('"', '""') + '"' for f in fields) + "\n"


TABLE = HEADER + row("A1", "peinture;beaux-arts", "tableau", "Ziem Félix (1821-1911) ; anonyme", "Venise", "H. 81 cm ; l. 65 cm",
                     "1950", "1880 vers", "", "Redon Odilon (1916) ; ancien fonds", "dit \"Le lac\"\nsur deux lignes", "INV 1",
                     "musée des beaux-arts", "Lyon") \
    + row("A2", "dessin", "tableau", "", "", "", "", "", "", "", "", "", "musée", "") \
    + row("A3", "Peinture", "", "", "", "", "", "", "20e siècle", "", "", "", "musée", "") \
    + row("A4", "peinture", "", "", "", "", "", "", "", "", "", "", "", "") \
    + row("A5", "peinture", "", "", "", "", "", "", "", "", "", "", "musée", "") \
    + "|".join(["A6", "peinture"]) + "\n"


def rewrite(root: Path) -> None:
    write(root / "records" / "smk_paintings.jsonl.gz", [
        smk_row(acquisition_date="1950-01-01T00:00:00Z", rights="https://creativecommons.org/publicdomain/mark/1.0/",
                dimensions=[{"part": "Netto", "type": "højde", "unit": "centimeter", "value": "39.5"}]),
        smk_row(object_number="KMS2", production_date=[]), smk_row(object_number="KMS1")])
    write(root / "records" / "rijks_paintings.jsonl.gz", [rijks_row("collection X, 1920; to the museum, 1960")])
    (root / "records" / "base-joconde.csv").write_text(TABLE, encoding="utf-8")
    write(root / "manifests" / "smk.jsonl", [{"id": "smk:KMS1", "url": "u", "out": "museums/smk/KMS1.jpg"}])
    (root / "images" / "museums" / "smk").mkdir(parents=True)
    (root / "images" / "museums" / "smk" / "KMS1.jpg").write_bytes(b"x")


def test_three_sources_publish_as_museum_records(tmp_path):
    root, labels, units = world(tmp_path)
    rewrite(root)
    reading = rec.read_all(root, labels, units)
    counts = reading.counts
    assert (counts["smk_painting"], counts["rijks_painting"], counts["joconde_painting"]) == (1, 1, 1)
    assert counts["smk_left_out_no_making_date"] == counts["smk_left_out_repeated"] == 1
    assert counts["joconde_rows_read"] == 6 and counts["joconde_left_out_not_painting_domain"] == 1
    assert counts["joconde_left_out_named_tableau_or_peinture_outside_the_domain"] == 1
    assert counts["joconde_left_out_latest_date_after_1945"] == counts["joconde_left_out_no_making_date"] == 1
    assert counts["joconde_left_out_no_museum"] == 1
    assert counts["joconde_left_out_wrong_length"] == 1
    assert reading.hashes[rec.JOCONDE_TABLE]
    found = {v.entity: v for v in reading.versions if v.doc_kind == "museum_painting"}
    smk = found["museum:smk:KMS1"].values[0].payload
    assert smk["image_path"] == "museums/smk/KMS1.jpg" and smk["image_licence"].startswith("https://creative")
    assert smk["acquisition_year"] == 1950 and smk["height_cm"] == "39.5" and "width_cm" not in smk
    joconde = found["museum:joconde:A1"]
    painting = joconde.values[0].payload
    assert json.loads(painting["artist_names"]) == ["Ziem Félix (1821-1911)", "anonyme"]
    assert painting["institution"] == "musée des beaux-arts, Lyon" and painting["accession_number"] == "INV 1"
    assert painting["provenance_verbatim"].startswith("Ancienne appartenance : Redon Odilon (1916)")
    assert 'dit "Le lac"\nsur deux lignes' in painting["provenance_verbatim"]
    assert "image_path" not in painting and painting["made_verbatim"] == "1880 vers"
    events = [v.payload for v in joconde.values[1:]]
    assert events[0]["start_year"] == 1916 and events[0]["party_role"] == "owner"
    assert "party_role" not in events[1]
    assert {v.doc_kind for v in reading.versions if v.entity.startswith("museum:rijks")} == {"museum_painting"}


def test_the_records_reach_the_war_gap_check_as_items(tmp_path):
    root, labels, units = world(tmp_path)
    rewrite(root)
    reading = rec.read_all(root, labels, units)
    pack = parse_pack(yaml.safe_load((_paths.ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8")))
    items = extract(pack, reading.versions, {}).items
    painting = next(i for i in items if i.term == "museum_painting" and i.entity == "museum:joconde:A1")
    assert painting.values["size_basis"] == mr.CM_STATED and painting.values["made_year"] == 1880
    steps = [i for i in items if i.term == "ownership_event" and i.entity == "museum:joconde:A1"]
    assert len(steps) == 2
    assert {i.values["sequence"]: i.values.get("event_type") for i in steps} == {1: None, 2: "unread"}
    events = [{"id": str(i.values["sequence"]), **{"a_" + k: w for k, w in i.values.items()}} for i in steps]
    subject = {"a_made_year": painting.values["made_year"], "a_acquisition_year": painting.values["acquisition_year"]}
    settings = {"first_year": "1933", "last_year": "1945", "max_break": "5"}
    found = war_gap(subject=subject, groups={"events": events}, settings=settings)
    assert found["outputs"]["war_gap"] == "undated"  # 1916, then 1950: the undated step may fill the break
    held = [e for e in events if e.get("a_party_role") == "owner"]
    found = war_gap(subject=subject, groups={"events": held}, settings=settings)
    assert found["outputs"]["war_gap"] == "held_over"  # a named former owner may have kept it


def gap(made_year, acquired, events):
    rows = [{"id": str(e["sequence"]), **{"a_" + k: v for k, v in rec._event(e, COUNTS()).items()}} for e in events]
    found = war_gap(subject={"a_made_year": made_year, "a_acquisition_year": acquired}, groups={"events": rows},
                    settings={"first_year": "1933", "last_year": "1945", "max_break": "5"})
    return found["outputs"]["war_gap"]


def test_a_rijks_holder_is_not_a_break():
    _, events = mr.read_rijks(rijks_row("collection Eduard Veltman (1878-1965), Bloemendaal, 1930; from whom, fl. 23,000, to the museum, 1952"), COUNTS())
    assert gap(1507, 1952, events) == "held_over"
    _, events = mr.read_rijks(rijks_row("on loan to the museum since 1889; on loan to the Gemeentemuseum, Delft, since 2003"), COUNTS())
    assert gap(1540, None, events) == "held_over"
    _, events = mr.read_rijks(rijks_row("sale, Paris, 1920; sale, London, 1955, to the museum"), COUNTS())
    assert gap(1540, 1955, events) == "open"


def test_a_smk_exhibition_or_book_is_no_ownership_date():
    counts = COUNTS()
    events = mr.smk_steps("1932: tilhørte Kunsthaus Malmede\n1935: udstillet Wiesbaden, nr. 186\n1950: Solgt", counts)
    assert [e["start_year"] for e in events] == [1932, None, 1950] and counts["smk_steps_dates_not_of_ownership"] == 1
    assert "1935" in events[1]["text"]


def test_a_smk_paragraph_is_split_into_sentences():
    events = mr.smk_steps("Solgt 27 oktober 1937 til Mr. Duits. Købt 7 november 1963; 2000 erhvervet af SMK", COUNTS())
    assert [e["start_year"] for e in events] == [1937, 1963, 2000]
    assert events[0]["text"] == "Solgt 27 oktober 1937 til Mr. Duits"


def test_a_step_reads_a_hyphenated_span_and_not_a_code():
    assert (mr.read_step(1, "Düsseldorf, 1942-44")["start_year"], mr.read_step(1, "Düsseldorf, 1942-44")["end_year"]) == (1942, 1944)
    assert mr.read_step(1, "Nell, 1941-1970")["end_year"] == 1970
    assert mr.read_step(1, "inv. SK-C-1920")["start_year"] is None


def test_a_heading_goes_and_its_step_stays():
    assert mr.rijks_steps("**For both**? Commissioned by X; his son") == ["? Commissioned by X", "his son"]
    assert mr.rijks_steps("Huis, ‘s-Graveland, 1900; collection X") == ["Huis, 's-Graveland, 1900", "collection X"]


def test_a_rijks_return_is_no_acquisition():
    counts = COUNTS()
    text = "from the dealer X, to the museum, 1903; on loan to Y; returned to the museum, September 1944"
    assert mr.read_rijks(rijks_row(text), counts)[0]["acquisition_year"] == 1903
    assert mr.read_rijks(rijks_row("sale, as Dutch School c. 1620, to the museum"), counts)[0]["acquisition_year"] is None


def test_joconde_sizes_refuse_a_slip_in_the_source():
    blank = (None, None, None)
    assert size("65, 5 H ; 54, 5 L") == (blank, {"joconde_size_broken_decimal"})
    assert size("Hauteur en m 0. 292 ; Largeur en m 0. 237") == (blank, {"joconde_size_broken_decimal"})
    assert size("H. 138, l. 118 m") == (blank, {"joconde_size_out_of_range"})
    assert size("Hauteur en m 814 ; Largeur en m 700") == (blank, {"joconde_size_out_of_range"})
    assert size("Hauteur (en cm) 0.812 ; Largeur (en cm) 0.6") == (blank, {"joconde_size_out_of_range"})
    assert size("115 H3 ; 107 L3") == (blank, {"joconde_size_numbered_code"})
    assert size("H. 72,3, l. 2,5, L. 59") == (blank, {"joconde_size_several"})
    assert size("Largeur panneau 1 en cm 190 ; Hauteur en cm 80")[0] == blank


def test_joconde_sizes_see_a_frame_named_after_a_depth():
    blank = (None, None, None)
    assert size("H. 130 cm ; l. 140 cm ; P. 13 cm (avec cadre)") == (blank, {"joconde_size_only_framed"})
    assert size("H. 117 cm ; l. 120 cm ; E. 15 cm (Hors tout)") == (blank, {"joconde_size_only_framed"})
    assert size("H. 40 ; L. 30 ; H. avec montage 60 ; L. avec montage 50")[0] == ("40", "30", mr.UNSTATED)
    assert size("H. 91 cm ; l. 73 cm ; E. 4 cm (Hors tout) ; H. 77 cm ; l. 59 cm (Vue)")[0] == ("77", "59", mr.CM_STATED)
    assert size("avec cadre : H. 90 ; L. 80 ; sans cadre : H. 70 ; L. 60")[0] == ("70", "60", mr.UNSTATED)
    assert size("H. 379 cm ; l. 231 cm ; pas de cadre")[0] == ("379", "231", mr.CM_STATED)
    assert size("H. 60 cm ; l. 50 cm ; Epaisseur avec cadre 4 cm")[0] == ("60", "50", mr.CM_STATED)
    assert size("H. 60 cm ; l. 50 cm ; Pds 3 kg (toile+cadre)")[0] == ("60", "50", mr.CM_STATED)
    assert size("H. 30 cm ; l. 36 cm (avec cadre) ; H. 15 cm ; l. 19 cm ; Poids 2 kg hors cadre")[0] == ("15", "19", mr.CM_STATED)


def test_joconde_year_of_a_deposit_is_no_acquisition():
    counts = COUNTS()
    years = mr.joconde_deposit_years("dépôt;Valence;musée", "1978 déposé")
    assert mr.joconde_acquired("1978 entrée matérielle", counts, years) is None
    assert counts["joconde_acquisition_deposit"] == 1
    assert mr.joconde_acquired("1950", counts, years) == 1950
    assert mr.joconde_acquired("1878", counts, mr.joconde_deposit_years("dépôt;Lyon", "1878/11/19")) == 1878
    assert mr.joconde_deposit_years("Valence", "1978") == set()


def test_joconde_lower_limit_or_artist_dates_are_no_making_date():
    assert made("1945 (Après)", "2e quart 20e siècle") == 1950
    assert made("1499 - 1546 (Dates de l'auteur)", "16e siècle") == 1600
    assert made("1880 après", "") is None


def test_a_read_that_stops_early_has_no_hash(tmp_path):
    root, labels, units = world(tmp_path)
    rewrite(root)
    src = rec.Sources(root, labels, units)
    next(src.stream(rec.JOCONDE_TABLE))
    assert rec.JOCONDE_TABLE not in src.hashes


def test_the_table_reader_takes_the_file_in_pieces():
    body = TABLE.encode("utf-8") + row("A7", *[""] * 15).encode("utf-8") * 200_000
    size_of_piece = 1 << 16
    pieces = [body[i:i + size_of_piece] for i in range(0, len(body), size_of_piece)]
    taken = []

    def feed():
        for piece in pieces:
            taken.append(piece)
            yield piece
    rows = mr.joconde_rows(feed(), COUNTS())
    first = next(rows)
    assert first["Reference"] == "A1" and first["Historique"] == 'dit "Le lac"\nsur deux lignes'
    assert len(pieces) > 40 and len(taken) < len(pieces) / 3  # the rest of the file is still unread


def test_two_years_in_smk_prose_are_not_a_firm_span():
    events = mr.smk_steps("Dødsboauktion 1916, kat. 24, Auktion Charlottenborg 6. juni 1944, kat. 68", COUNTS())
    assert (events[0]["start_year"], events[0]["end_year"], events[0]["uncertain"]) == (1916, 1944, True)


def smk_gap(made_year, acquired, text):
    return gap(made_year, acquired, mr.smk_steps(text, COUNTS()))


def rijks_gap(made_year, acquired, text):
    return gap(made_year, acquired, mr.read_rijks(rijks_row(text), COUNTS())[1])


# The records' own words, so a change to the readers is tested against what was misread.
KMS4580 = ("Maleriet blev ca. 1855 bestilt af rektor Martin Hammerich til dennes hjem på Borgerdydskolen på Christianshavn; "
           "i 1865 tog Hammerich maleriet med sig, da han flyttede til Iselingen. I dennes familie, indtil kaptajn Svend "
           "Hammerich solgte maleriet til museet 5. juli 1951.")
KMS8224 = ("Dansk privateje siden 1836 (maleriet er i en original Damborg-ramme). Sat til salg hos Crafoord, Nellemann & "
           "Thomsen den 10. december 2001 (auktion nr. 11, kat.nr. 44).")
KMS7694 = ("Stiftsamtmand, kammerherre Christopher von Bülow til Nordfeld og Aulebæksgaard; enkebaronesse Isabella Güldencrone, "
           "f. Bülow, 1872 (jfr. Ph. Weilbach); lensbaron Carl Gyldenkrone, 1873; lensbaron Holger Gyldenkrone, 1898 (jfr. Hannover); "
           "lensbaronesse Rigmor Gyldenkrone, 1927; Winkel og Magnussen, Auktion nr. 253, 10. feb. 1940, kat.nr. 1; grosserer Arvid "
           "Nilssons samling, København, 1945 (jfr. Dansk Kunst i Privat Eje, vol. 2). Bruun Rasmussen, Auktion nr. 607, 29. november "
           "1994, kat. 33 (ikke solgt). Solgt efterfølgende til museet gennem Bruun Rasmussen.")
KMS6657 = ("Kunstnerens dødsboauktion 1916, kat. 24. Alfred Bramsen (1918). Auktion Charlottenborg 6. juni 1944, kat. 68. "
           "Maleren Th. Hagedorn Olsen. Solgt af denne til museet 2. oktober 1970.")
KMS7319 = ("- 1780rne: i Palazzo Caregha, Genova (se andre bemærkninger) (ifgl. oplysninger fra Patrick Matthiesen)\r\n"
           "- ca. 1950: Julius Weitzner, London (ifgl. oplysninger fra Patrick Matthiesen)")
KMS7460 = "- 1803, 14. okt.: malermester Harders auktion, København, kat.nr. 90 (\"Blafongen\" i KMS' arkiveksemplar tilføjet: \"ej solgt\".)"
KMS6640 = ("Tilhørte i 1901 maleren Vilhelm Kyhn (jf. Hannover 1901); Vilhelm Kyhns dødsboauktion 27. okt. 1903, kat. 78; købt af "
           "Jørgensen, Gl. Køgevej; tilh. 1922 Martin Grosell (udst. Stockholm); M. Grosells auktion, Winkel & Magnussen, 8. april "
           "1932, kat. 46; Arne Bruun Rasmussens auktioner, auktion nr. 242A, 9. december 1969, kat. 88; her købt af museet.")
KMS6852 = ("Arvet af Frederik VII, straks skænket til grevinde Danner. Solgt på auktionen efter Frederik VII, 7. okt. 1864, kat.nr. 43.")
KMS8579 = ("Formodentlig solgt på Eckersbergs dødboauktion 17. januar 1854 (Se Referencer). Sandsynligvis købt her af billedhuggeren "
           "Georg Christian Freund. Solgt på dennes dødsboauktion den 7. november 1900 som et maleri af Købke (kat. 244: \"To "
           "Luftstudier i Olie\"). Deponeret på museet 22. oktober 2008 fra privat samler og derefter skænket til museet.")


@pytest.mark.parametrize("made_year,acquired_year,text", [
    (1857, 1951, KMS4580),  # stayed in the family until the museum bought it
    (1836, 2001, KMS8224),  # "Danish private ownership since 1836"
    (1810, 1995, KMS7694),  # a named baroness in 1927, and five years after the 1940 sale
    (1902, 1970, KMS6657),  # a buyer named after the sale
    (1615, 1986, KMS7319),  # the palace that held it
    (1739, 1988, KMS7460),  # "not sold"
])
def test_danish_words_for_a_holder_are_no_gap(made_year, acquired_year, text):
    assert smk_gap(made_year, acquired_year, text) == "held_over"


@pytest.mark.parametrize("made_year,acquired_year,text", [(1840, 1969, KMS6640), (1818, 1975, KMS6852), (1826, 2008, KMS8579)])
def test_a_danish_sale_with_no_buyer_stays_a_finding(made_year, acquired_year, text):
    assert smk_gap(made_year, acquired_year, text) == "open"


def test_danish_words_not_understood_are_no_gap():
    assert smk_gap(1800, 1950, "Noget skete i 1920. Bruun Rasmussen auktion nr. 1, 1950, kat. 2") == "unread"
    assert smk_gap(1800, 1950, "Solgt på auktion 1920. Noget skete i 1950") == "unread"
    assert smk_gap(1800, 1950, "1930: cf. Louise af Danners auktion; Bruun Rasmussen auktion nr. 1, 1950, kat. 2") == "unread"
    steps = mr.smk_steps("Solgt på auktion 1920. Købt af Jens Holm 1930. Noget skete i 1935", COUNTS())
    assert [s.get("event_type") for s in steps] == [None, None, "unread"]
    assert steps[1]["party_role"] == "owner" and "party_role" not in steps[2]


@pytest.mark.parametrize("text", [
    "Solgt den 16. oktober 1920 til P. W. Sivertsen for 50 Rdl",
    "1920 29. juli: Solgt på dennes auktion sammesteds, som kat.nr. 575 (\"Nicolas Poussin\") til udenrigsminister Gustav Rasmussen",
    "Poul Gammelbo erhvervede maleriet på Bruun Rasmussen auktion i 1920",
    "Solgt 1920 af J. Böhler til H. Stegmann ved auktion i Gal. Helbing",
])
def test_a_danish_sale_that_names_a_buyer_is_no_gap(text):
    steps = mr.smk_steps(text, COUNTS())
    assert steps[0].get("event_type") == "holding" or steps[0].get("party_role") == "owner"
    assert smk_gap(1800, 1950, text + "; Bruun Rasmussen auktion nr. 1, 1950, kat. 2") == "held_over"


def test_a_reader_sets_no_party_of_its_own_so_other_checks_see_no_change():
    steps = [*mr.smk_steps(KMS7694 + " " + KMS8224 + " Noget skete i 1935", COUNTS()),
             *mr.read_rijks(rijks_row("or Graham Kinnaird, 1929; schenking Felix Meritis, 1921; gezien, 1920"), COUNTS())[1],
             *mr.joconde_steps("Collection privée, Duhem Henri, 1920 (à une date inconnue.) ; ancien fonds")]
    typed = [s for s in steps if s.get("event_type")]
    assert {s["event_type"] for s in typed} == {"holding", "unread"}
    assert not any("party_name" in s or "party_role" in s for s in typed)


def test_the_rijks_second_holder_and_a_buyer_after_the_price_are_no_gap():
    text = ("collection Kenneth Fitzgerald Kinnaird, 12th Lord (1880-1972), Rossie Priory, 1929; or Graham Charles Kinnaird, "
            "13th Lord (1912-1997), Rossie Priory, 1929; his sale et al., London (Christie’s), 21 June 1946, no. 36, to the dealer Kauffman")
    assert rijks_gap(1560, 1948, text) == "held_over"
    text = ("sale London (Christie’s), 1 July 1927, no. 26, fl. 13,500, Isaäc de Bruijn (1872-1953), Spiez and Muri, near Bern; "
            "donated to the museum by Isaäc de Bruijn, 1949")
    assert rijks_gap(1679, 1961, text) == "held_over"


def test_dutch_is_read_as_dutch():
    text = "Veiling Amsterdam (F. Muller), 28 november 1911, nr. 15 (als Jan van der Heyden); aangekocht van Willy C.J. Kock, Amsterdam, 1960."
    assert rijks_gap(1735, None, text) == "open"
    assert rijks_gap(1735, 1950, "collectie Norman Armour (1887-1982), Den Haag, 1921; veiling Amsterdam, 1950") == "held_over"
    assert rijks_gap(1735, 1950, "schenking Felix Meritis, Amsterdam, 1921; veiling Amsterdam, 1950") == "held_over"
    assert rijks_gap(1735, 1950, "vererfd binnen de familie, 1921; veiling Amsterdam, 1950") == "held_over"
    assert rijks_gap(1735, 1950, "J. de Groot, Amsterdam, tot 1921; veiling Amsterdam, 1950") == "held_over"


@pytest.mark.parametrize("first_step", [
    "verkocht aan J. Goudstikker, 1920", "veiling Amsterdam, 1920, niet verkocht", "veiling Amsterdam, 1920, ingekocht",
    "veiling Amsterdam, 1920, koper J. Goudstikker", "veiling Amsterdam, 1920, f 1200, J. Goudstikker", "vererfd aan Witte de With, 1920"])
def test_a_dutch_sale_that_names_a_buyer_or_did_not_sell_is_no_gap(first_step):
    assert rijks_gap(1735, 1950, f"{first_step}; veiling Amsterdam, 1950") == "held_over"


def test_a_dutch_sale_that_names_no_buyer_stays_a_break():
    assert rijks_gap(1735, 1950, "geveild te Amsterdam, 1920; veiling Amsterdam, 1950") == "open"


@pytest.mark.parametrize("text", ["gezien door de koning, 1920; veiling Amsterdam, 1950",
                                  "veiling Amsterdam, 1920; opgedoken bij een handelaar, 1950",
                                  "ontvreemd in 1920; veiling Amsterdam, 1950",
                                  "(ontvreemd), 1920; veiling Amsterdam, 1950",
                                  "‘gezien door de koning’, 1920; veiling Amsterdam, 1950",
                                  "Ленинград, 1920; veiling Amsterdam, 1950"])
def test_dutch_words_not_understood_are_no_gap(text):
    assert rijks_gap(1735, 1950, text) == "unread"


def test_only_words_outside_quotation_tell_the_language():
    for text in ("sale, Paris, 1920, no. 8 (‘een schilderij door de meester’)", "sale, Paris, 1920, no. 8 (‘uit de collectie Six’)"):
        assert not mr.rijks_step(1, text).get("event_type")
    assert mr.rijks_step(1, "gezien, 1920 (‘the sale of a picture’)")["event_type"] == "unread"
    assert not mr.rijks_step(1, "…").get("event_type") and not mr.rijks_step(1, "Inv.").get("event_type")


def test_dutch_hedges_and_loose_dates():
    assert mr.read_step(1, "mogelijk collectie Six, 1920")["uncertain"]
    assert mr.read_step(1, "vermoedelijk gekocht, 1920")["uncertain"]
    assert mr.read_step(1, "tussen 1920 en 1930")["uncertain"]
    assert [mr.read_step(1, text)["date_qualifier"] for text in ("vóór 1920", "voor 1920", "na 1920", "omstreeks 1920")] == [
        "before", "before", "after", "circa"]


def test_french_holder_unknown_is_read_as_the_source_says():
    text = ("Collection privée, Inconnue, 1917, 1918, (Peinture disparue pendant la Première Guerre mondiale en 1917-1918.) ; "
            "Marchand, Heine Holger, 2012 janvier 31")
    assert gap(1826, 2012, mr.joconde_steps(text)) == "open"
    assert not mr.joconde_steps("Collection particulière, Inconnu, 1949, 1992, Paris")[0].get("event_type")


@pytest.mark.parametrize("piece", ["Collection privée, Inconnue, 1920, (Acquis par Henri Durand.)", "Collection Dupont inconnue, 1920",
                                   "Collection privée, Inconnue, 1920, Vendue a Durand",
                                   "Collection privée, Inconnue, 1920, (Disparue, retrouvée chez Henri Durand en 1925.)"])
def test_french_inconnue_beside_a_name_is_not_read_as_no_holder(piece):
    assert gap(1826, 2012, mr.joconde_steps(f"{piece} ; Marchand, Holger, 2012")) == "unread"


def test_french_inconnue_in_a_bracket_with_a_bracket_inside_keeps_the_holder():
    piece = ("Ancienne collection, SAS Léon, 1999, (Au moment de l'achat, le propriétaire du tableau est alors inconnu, "
             "suite à l'achat de l'Etude (inv. 999.10.1))")
    assert mr.joconde_steps(piece)[0]["event_type"] == "holding"


def test_french_inconnue_about_a_date_keeps_the_holder():
    steps = mr.joconde_steps("Collection privée, Duhem Henri, 1920 (Acquis par Henri Duhem à une date inconnue.) ; Marchand, Holger, 2012")
    assert steps[0]["event_type"] == "holding" and "party_name" not in steps[0]
    assert gap(1826, 2012, steps) == "held_over"


@pytest.mark.parametrize("piece,want", [
    ("ancien fonds, 1920", "unread"), ("provient de l'Hôtel-Dieu, date d'entrée au musée inconnue, 1920", "unread"),
    ("? 1920", "no_prewar_record")])  # a question mark makes the date no anchor at all
def test_french_words_that_name_no_holder_and_say_no_gap_are_unread(piece, want):
    steps = mr.joconde_steps(f"{piece} ; Marchand, Holger, 2012")
    assert steps[0]["event_type"] == "unread"
    assert gap(1826, 2012, steps) == want


def test_a_search_address_in_a_french_step_records_no_seizure():
    steps = mr.joconde_steps(
        "Collection particulière, Harth Paul, Paris;Collection particulière, Pacquement Marguerite, 1943 (Registre d'achat de la "
        "galerie, Fondation Wildenstein-Plattner (https://www.google.com/search?q=paul+harth+looted&rlz=1C1GCEB&biw=1920&sclient=gws-wiz) "
        ": 21 mai 1943, 2 750 000 francs);Collection particulière, Eknayan Myran, 1943, 1985, Neuilly-sur-Seine")
    assert gap(1888, 1997, steps) == "no_prewar_record"
