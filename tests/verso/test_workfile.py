"""A work's research file: each record shown as itself, nothing re-dated, re-ordered or re-worded.

The named cases come from the real export, read by hand on 2026-11-09: MNR 442 (Knupfer), MNR 940 (Gerung), the Munich
card 1406 (Titus) and NGA 1937.1.76 (Lucretia)."""
import json
import os
import sqlite3
from pathlib import Path

import pytest

from test_works import BCARD, BOUDIN, index  # noqa: F401  (the works fixture)
from services.verso import placemap as PM, reader as R, workbench as W, workfile as WF, works as WK

NGA = ("Jean-Joseph-Pierre-Augustin Lapeyrière [1779-1831, known as Augustin Lapeyrière, then de Lapeyrière], Paris; (his sale, Galerie Le Brun, Paris, 19 April 1825 and days following, no. 143). "
       "Michael M. Zachary [d. 1837], London;[1] (sale, Phillips, London, 14-15 April 1826, 1st day, no. 64, bought in); (Zachary sale, Phillips, London, 31 May 1828, no. 25); "
       "purchased by Sir Thomas Lawrence [1769-1830] for Hugh Andrew Johnstone Munro [1797-1864], London.[2] (M. Knoedler & Co., New York and Paris); "
       "sold November 1921 to Andrew W. Mellon, Pittsburgh and Washington, D.C.; gift 1937 to NGA.")
NGA_STEPS = ["Jean-Joseph-Pierre-Augustin Lapeyrière [1779-1831, known as Augustin Lapeyrière, then de Lapeyrière], Paris", "(his sale, Galerie Le Brun, Paris, 19 April 1825 and days following, no. 143)",
             "Michael M. Zachary [d. 1837], London", "[1] (sale, Phillips, London, 14-15 April 1826, 1st day, no. 64, bought in)", "(Zachary sale, Phillips, London, 31 May 1828, no. 25)",
             "purchased by Sir Thomas Lawrence [1769-1830] for Hugh Andrew Johnstone Munro [1797-1864], London.[2]", "(M. Knoedler & Co., New York and Paris)",
             "sold November 1921 to Andrew W. Mellon, Pittsburgh and Washington, D.C", "gift 1937 to NGA"]


def test_a_museum_history_is_only_broken_into_lines_and_keeps_the_museums_punctuation():
    lines = WF.museum_lines(NGA, NGA_STEPS)
    assert " ".join(lines) == NGA                                  # every character, in order
    assert lines[2] == "Michael M. Zachary [d. 1837], London;[1]"  # a note mark stays with the line it closes
    assert lines[3] == "(sale, Phillips, London, 14-15 April 1826, 1st day, no. 64, bought in);"
    assert lines[5].endswith("London.[2]") and lines[-1] == "gift 1937 to NGA."
    assert lines[-2] == "sold November 1921 to Andrew W. Mellon, Pittsburgh and Washington, D.C.;"   # an initial's full stop breaks no line


def test_a_line_breaks_only_after_the_museums_own_separator_and_at_its_own_line_breaks():
    cleveland = "Possibly Georges Petit [1856-1920] Paris, France\n1918 (possibly sold to dealer Duval-Fleury, Paris, France, February 14, 1918)\n1918–1923 Wilhelm Hansen [1868-1936] Copenhagen, Denmark"
    steps = ["Possibly Georges Petit [1856-1920] Paris, France", "(possibly sold to dealer Duval-Fleury, Paris, France, February 14, 1918)", "Wilhelm Hansen [1868-1936] Copenhagen, Denmark"]
    assert WF.museum_lines(cleveland, steps) == cleveland.split("\n")          # "1918" is never cut from its line
    assert WF.museum_lines("A; B. C", ["Z", "B", "missing"]) == ["A;", "B. C"]  # a step that is not found breaks nothing


def test_a_museum_history_says_which_note_marks_it_carries_and_holds_no_notes():
    record = {"id": "museum:nga:83", "kind": "museum", "fields": [{"label": "Ownership history", "value": NGA}], "chain": {"entries": [{"step": {"text": s}} for s in NGA_STEPS]}}
    history = WF.museum_history(record)
    assert history["note_marks"] == [1, 2] and history["lang"] is None and len(history["lines"]) == 9
    assert WF.museum_history({"id": "museum:joconde:1", "kind": "museum", "fields": [{"label": "Ownership history", "value": "Ancienne appartenance : X [1540]"}]})["note_marks"] == []
    assert WF.museum_history({"id": "museum:joconde:1", "kind": "museum", "fields": [{"label": "Ownership history", "value": "Ancienne appartenance : X"}]})["lang"] == "fr"
    assert WF.museum_history({"id": "museum:nga:1", "kind": "museum", "fields": []}) is None


SENTENCES = {"Le panneau est acheté le 20 novembre 1940 à Paris par Karl Haberstock à Hugo Engel (1) et revendu au musée de Linz (2).": "The panel was bought in Paris on 20 November 1940 by Karl Haberstock from Hugo Engel (1) and resold to the Linz museum (2).",
             "Le panneau est enregistré au Central Collecting Point de Munich sous le numéro 4544.": "The panel was recorded at the Munich Central Collecting Point under number 4544.",
             "Paris.": "Paris."}


def test_a_notice_history_keeps_its_paragraphs_and_order_and_the_english_keeps_the_note_marks():
    text = ("Le panneau est acheté le 20 novembre 1940 à Paris par Karl Haberstock à Hugo Engel (1) et revendu au musée de Linz (2).\n \n"
            "Le panneau est enregistré au Central Collecting Point de Munich sous le numéro 4544.")
    history = WF.notice_history(text, WF.English(SENTENCES))
    assert [p["fr"] for p in history["paragraphs"]] == [t.strip() for t in text.split("\n \n")]
    assert history["paragraphs"][0]["en"] == [{"en": SENTENCES[text.split("\n")[0]]}] and "(1)" in history["paragraphs"][0]["en"][0]["en"]
    assert history["translated"]


def test_text_with_no_stored_sentence_stays_in_french_in_place_and_a_short_sentence_is_not_found_inside_another():
    english = WF.English(SENTENCES)
    pieces = english.paragraph("Dort als Inventar übernommen. Le panneau est enregistré au Central Collecting Point de Munich sous le numéro 4544. Vendu à Paris.")
    assert pieces == [{"fr": "Dort als Inventar übernommen."}, {"en": SENTENCES["Le panneau est enregistré au Central Collecting Point de Munich sous le numéro 4544."]}, {"fr": "Vendu à Paris."}]
    assert english.paragraph("Vendu. Paris.") == [{"fr": "Vendu."}, {"en": "Paris."}]
    assert WF.notice_history("Rien de traduit.", english)["translated"] is False


def test_notes_are_the_notices_own_lines_with_their_numbers():
    assert WF.notes("(1) MEAE/209SUP323 C47 et 209SUP482 P167.\n(2) Bundesarchiv BAK B323/564.\nSans numéro.") == [
        {"n": "1", "text": "MEAE/209SUP323 C47 et 209SUP482 P167."}, {"n": "2", "text": "Bundesarchiv BAK B323/564."}, {"n": "", "text": "Sans numéro."}]
    assert WF.notes(None) == []


def _record(rid, kind, compare, **more):
    return {"id": rid, "kind": kind, "kind_label": kind, "title": more.pop("title", rid), "artist": None, "source": more.pop("source", {"name": kind, "ref": rid}), "fields": [], "compare": compare, **more}


def test_identification_gives_each_records_own_words_and_merges_only_what_is_written_the_same():
    notice = _record("notice:MNR00940", "notice", {"artist": ["GERUNG Mathis"], "material": ["Peinture", "Bois ; peinture"], "title": ["La Destruction de Troie"]}, kind_label="French notice")
    cards = [_record(f"card:{i}", "card", {"artist": ["Gerung, M"], "material": ["Painting"]}, source={"name": "National Archives", "ref": "Card 8757", "series": s})
             for i, s in enumerate(("Munich accession cards", "Munich accession cards", "Munich Linz cards"))]
    ledger = _record("ledger:K-1", "ledger", {"date": ["1924"], "title": ["La Ferme"]}, source={"name": "M. Knoedler & Co.", "ref": "K-1"})
    rows = {r["key"]: r["values"] for r in WF.identification([notice, *cards, ledger])}
    # A card's name is the archive catalogue's name for the card, not the artist: it has its own row.
    assert rows["artist"] == [{"parts": ["GERUNG Mathis"], "lang": "fr", "from": ["French notice"]}]
    assert rows["catalogue"] == [{"parts": ["Gerung, M"], "lang": None, "from": ["Munich accession card ×2", "Munich Linz card"]}]
    assert [r["key"] for r in WF.identification([notice, *cards, ledger])][:2] == ["artist", "catalogue"]
    assert rows["material"][0]["parts"] == ["Peinture", "Bois ; peinture"]      # one record's values stay together
    assert "date" not in rows                                                   # a ledger entry's date is not the date the work was made
    assert WF.titles([notice, ledger], "La Destruction de Troie") == [{"title": "La Ferme", "from": ["M. Knoedler & Co. ledger"]}]


def test_a_wikidata_item_adds_no_fields_of_its_own_to_its_section_and_keeps_them_all_in_its_full_list():
    item = {"id": "wikidata:Q1", "kind": "wikidata", "title": "Scène galante", "source": {"name": "Wikidata", "ref": "Q1", "url": "https://www.wikidata.org/wiki/Q1"},
            "fields": [{"label": "Title", "value": "Scène galante"}, {"label": "Munich number stated", "value": "4544"}]}
    section = WF.record_section(item, ["Both state MNR 442."], WF.English({}))
    assert section["facts"] == [] and len(section["fields"]) == 2 and section["why"] == ["Both state MNR 442."] and section["label"] == "Wikidata"


def test_a_card_is_cited_by_the_archives_film_roll_series_and_identifier():
    card = {"id": "card:167383990", "kind": "card", "title": "Titus", "source": {"name": "National Archives", "ref": "Card 1406/Aussee 1205", "url": "https://catalog.archives.gov/id/167383990", "series": "Munich accession cards"},
            "fields": [{"label": "Microfilm publication", "value": "M1946"}, {"label": "Roll", "value": "164"}, {"label": "National Archives identifier", "value": "167383990"}]}
    card["artist"] = "Nicolas, Etienne"      # the catalogue's name for the card: here the presumed owner
    assert WF.citation_parts(card) == {"title": "Titus", "artist": None, "source": "National Archives (United States), microfilm publication M1946, roll 164, Munich accession cards",
                                       "identifier": "Card 1406/Aussee 1205, National Archives identifier 167383990", "uri": "https://catalog.archives.gov/id/167383990",
                                       "text_of": "Machine reading of the card by the National Archives; it has errors, read the scan"}
    section = WF.record_section(card, [], WF.English({}))
    assert section["artist"] is None and section["catalogued"] == "Nicolas, Etienne" and section["ref"] == "1406/Aussee 1205"
    museum = {"id": "museum:nga:83", "kind": "museum", "title": "Lucretia", "artist": "Rembrandt van Rijn", "source": {"name": "National Gallery of Art", "ref": "1937.1.76", "url": None}, "fields": []}
    assert WF.citation_parts(museum) == {"title": "Lucretia", "artist": "Rembrandt van Rijn", "source": "National Gallery of Art", "identifier": "accession number 1937.1.76", "uri": None,
                                         "text_of": "Ownership history as published by the museum"}


def test_a_works_page_carries_its_file_with_every_record_and_the_numbers_they_state(index):  # noqa: F811
    page = index.work(BOUDIN)
    file = page["file"]
    assert [r["id"] for r in file["records"]][0] == BOUDIN and {r["id"] for r in file["records"]} == {r["id"] for r in page["records"]}
    card = next(r for r in file["records"] if r["id"] == BCARD)
    assert card["why"] == ["Wikidata item Q17493818 states MNR 188 and Munich number 4833, and the artist's family name agrees."] and card["label"] == "Munich accession card" and card["ref"] == BCARD.split(":")[1]
    stated = {(n["kind"], n["value"]): [s["record"] for s in n["stated"]] for n in file["numbers"]["stated"]}
    assert stated[("mnr", "MNR 188")][0] == BOUDIN and stated[("munich", "4833")] == [BCARD]
    assert file["numbers"]["others"] == {"total": 0, "items": []}
    notice = file["records"][0]
    assert [f["label"] for f in notice["facts"]] == ["Ministry’s category", "Kept at", "Assigned to"] and all(f["lang"] == "fr" for f in notice["facts"])


def test_a_record_outside_the_work_that_states_its_number_is_named_with_the_number_it_shares(index):  # noqa: F811
    # Munich 77: a card, and a Wikidata item whose artist is another, so the two are not read together.
    file = index.work("card:799")["file"]
    assert [r["id"] for r in file["records"]] == ["card:799"]
    others = file["numbers"]["others"]
    assert others["total"] == 1 and others["items"][0]["id"] == "wikidata:Q777" and others["items"][0]["shares"] == ["Munich number 77"]
    assert others["items"][0]["artist"] == "Rembrandt" and others["items"][0]["catalogued"] is None
    # Seen from the Wikidata item, the card is the other record: its name is the catalogue's, not an artist's.
    card = index.work("wikidata:Q777")["file"]["numbers"]["others"]["items"][0]
    assert card["id"] == "card:799" and card["artist"] is None and card["catalogued"] == "Kalf, W"
    assert "rows" not in index.work("card:799")["story"] and "listed" not in index.work("card:799")["file"]["records"][0]


BUNDLE = os.environ.get("ATLAS_PROOF_FINDINGS")


@pytest.fixture(scope="module")
def real():
    if not BUNDLE:
        pytest.skip("Set ATLAS_PROOF_FINDINGS to the real findings folder to read the real records.")
    root = Path(BUNDLE)
    return W.RecordStore(root / "records.sqlite"), WF.English(R.load_translations(root))


def _file(real, *ids):
    store, english = real
    return WF.build(ids[0], [store.body(i) for i in ids], [], store, english, store.body(ids[0])["title"])


def test_on_the_real_export_mnr_442_states_its_munich_and_linz_numbers_and_names_the_card_not_read_with_it(real):
    file = _file(real, "notice:MNR00442", "wikidata:Q111644611")
    stated = {n["label"]: n for n in file["numbers"]["stated"]}
    assert stated["Munich number"]["value"] == "4544" and stated["Linz number"]["value"] == "1607" and stated["MNR number"]["value"] == "MNR 442"
    assert [(o["id"], o["shares"]) for o in file["numbers"]["others"]["items"]] == [("card:167410615", ["Munich number 4544"])]
    notice = file["records"][0]
    assert len(notice["history"]["paragraphs"]) == 3 and [n["n"] for n in notice["notes"]] == ["1", "2", "3"]
    assert all(len(p["en"]) == 1 and "en" in p["en"][0] for p in notice["history"]["paragraphs"])
    card = file["numbers"]["others"]["items"][0]
    assert card["artist"] is None and card["catalogued"] == "Engel, [Blank]"     # the catalogue files the card under the presumed owner


def test_on_the_real_export_every_notice_history_comes_back_whole_and_mostly_in_english(real):
    store, english = real
    french = english_chars = 0
    for (body,) in store.db().execute("select body from records where kind = 'notice'"):
        text = WF.field(json.loads(body), "Historique")
        history = WF.notice_history(text, english)
        assert [p["fr"] for p in history["paragraphs"]] == [WF.norm(p) for p in text.split("\n") if WF.norm(p)]
        for p in history["paragraphs"]:
            french += sum(len(x["fr"]) for x in p["en"] if "fr" in x)
            english_chars += sum(len(x["en"]) for x in p["en"] if "en" in x)
    assert english_chars > 20 * french          # the stored English covers the histories; what it lacks stays in French


def test_on_the_real_export_a_museum_history_is_never_changed_by_its_line_breaks(real):
    store, _ = real
    seen = 0
    for (body,) in store.db().execute("select body from records where kind = 'museum' and id like 'museum:nga:%' limit 600"):
        record = json.loads(body)
        text = WF.field(record, "Ownership history")
        if not text:
            continue
        history = WF.museum_history(record)
        assert "".join(history["lines"]).replace(" ", "") == "".join(text.split())
        seen += 1
    assert seen > 300


def test_a_size_kept_as_a_museums_structured_list_is_set_out_in_the_museums_own_words():
    smk = ('[{"notes": "1160 x 980 mm", "part": "Netto", "type": "højde", "unit": "centimeter", "value": "116"}, {"notes": "1160 x 980 mm", "part": "Netto", "type": "bredde", "unit": "centimeter", "value": "98"}, '
           '{"notes": "1285 x 1116 x 80 mm", "part": "Brutto", "type": "højde", "unit": "centimeter", "value": "128.5"}]')
    assert WF.structured_size(smk) == ["Netto: højde 116 centimeter, bredde 98 centimeter (1160 x 980 mm)", "Brutto: højde 128.5 centimeter (1285 x 1116 x 80 mm)"]
    assert WF.structured_size('[{"type": "højde", "value": "39.5"}]') == ["højde 39.5"]
    assert WF.structured_size("H. 0,49 ; La. 0,68 m.") == ["H. 0,49 ; La. 0,68 m."] and WF.structured_size("[{broken") == ["[{broken"]
    record = _record("museum:smk:KMSsp146", "museum", {"size": [smk]}, source={"name": "Statens Museum for Kunst", "ref": "KMSsp146"})
    assert WF.identification([record])[0]["values"][0] == {"parts": WF.structured_size(smk), "lang": "da", "from": ["Statens Museum for Kunst"]}


def test_on_the_real_export_no_identification_value_is_left_as_a_structured_dump(real):
    store, _ = real
    for (body,) in store.db().execute("select body from records where id like 'museum:smk:%' limit 400"):
        for row in WF.identification([json.loads(body)]):
            assert not any(part.startswith(("[{", "{")) for value in row["values"] for part in value["parts"])
