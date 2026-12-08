"""The records export: small real-shaped rows, no database. It needs no OKG."""
import json
import sqlite3
from pathlib import Path

import pytest
import yaml

from tests import _paths  # noqa: F401
import export_findings as F
import export_records as X

GEN = "okg:provenance:branch:default:gen:20261106T171634534681Z:e54c68b9f889"
NARA = "US National Archives catalogue; use restriction not stated in the row read"
NARA_URL = "https://catalog.archives.gov/medialz/microfilm-publications/x/"


def doc(kind, entity, version, values):
    return {"doc_kind": kind, "entity": entity, "family": version, "version": version, "values": values}


def value(key, payload, name=None):
    return {"key": key, "name": name or key, "payload": payload}


def card(naid, number, subject, text="", series="munich_accessions", **more):
    return {"naid": naid, "series": series, "title_verbatim": f"Paintings: {subject}, Property Card Number {number}", "subject_verbatim": subject, "classification_verbatim": "Paintings",
            "card_number_verbatim": number, "munich_no": number.split()[0], "depot_name": "Aussee", "depot_no": "678", "other_no": None, "associated_name_verbatim": "Winterhalter, F X",
            "microfilm": "M1946", "roll": 158, "images": [{"object_id": "1", "download_url": NARA_URL + "1.jpg", "extracted_text": text}, {"object_id": "2", "download_url": NARA_URL + "2.jpg", "extracted_text": "Exit 25.6."}], **more}


def versions():
    return [
        doc("french_notice", "notice:MNR00234", "pop:MNR00234", [
            value("notice", {"ref": "MNR00234", "title": "Portrait du prince", "inventory_number": "MNR 234", "artist_verbatim": "KRUGER Franz", "collection": "mnr",
                             "dimensions_verbatim": "H. 1,31 ; La. 1,04 m.",
                             "provenance_verbatim": "Acheté le 7 juillet 1941 par Dietrich, qui le revend en mars 1942 au musée de Linz (numéro 2225).\n\nAttribué au Louvre en 1950."}, "french_notice"),
            value("n0", {"number": "1758", "names_depot": True, "sentence_verbatim": "1758 : numéro du Central Collecting Point de Munich.", "found_in": "Autres numéros"}, "notice_number"),
            value("n1", {"number": "2225", "names_depot": False, "sentence_verbatim": "musée de Linz (numéro 2225)", "found_in": "Historique"}, "notice_number")]),
        doc("mnr_statement", "notice:MNR00234", "wikidata:Q1:769", [value("statement", {"number_verbatim": "769", "qid": "Q1", "ref": "MNR00234"}, "mnr_statement")]),
        doc("stated_number", "munich:769", "wikidata:Q1:769", [value("item", {
            "qid": "Q1", "number_verbatim": "769", "title": "Portrait d'amiral", "titles_verbatim": '["Portrait d\'amiral", "Portrait of admiral"]', "object_type": "painting",
            "creator_name": '["Franz Xaver Winterhalter"]', "other_ids": '{"mnr": "MNR00234"}', "image_path": "commons/a.jpg", "image_licence": "Public domain",
            "heights_cm": '["132.5"]', "widths_cm": '["104"]', "sizes_verbatim": '{"height": [["132.5", "Q174728"]], "width": [["104", "Q174728"]]}'}, "stated_number")]),
        doc("stated_number", "munich:1758", "wikidata:Q2:1758", [value("item", {"qid": "Q2", "number_verbatim": "1758", "title": "Landschaft", "object_type": "painting",
                                                                               "image_path": "commons/b.jpg", "image_licence": "CC BY-SA 4.0"}, "stated_number")]),
        doc("property_card", "munich:769", "card:11", [value("card", {"naid": "11", "series": "munich_accessions"}, "property_card")]),
        doc("museum_painting", "museum:nga:1", "catalogue:1", [
            value("painting", {"title": "Madame", "institution": "A museum", "artist_names": '["Ingres"]', "accession_number": "1943.246", "provenance_verbatim": "x", "made_year": 1820,
                               "height_cm": "100", "width_cm": "80"}, "museum_painting"),
            value("ev1", {"sequence": 1, "start_year": 1920, "end_year": 1933, "text_verbatim": "Paul, Berlin, by 1920", "party_name": "Paul", "party_role": "owner", "event_type": "unknown"}, "ownership_event"),
            value("ev2", {"sequence": 2, "text_verbatim": "private collection", "event_type": "unknown"}, "ownership_event"),
            value("ev3", {"sequence": 3, "start_year": 1946, "end_year": 1946, "text_verbatim": "sold 1946 to Knoedler", "party_name": "Knoedler", "names_dealer": True, "event_type": "sale", "uncertain": True}, "ownership_event")]),
        doc("ledger_entry", "museum:nga:1", "ledger:K-1", [value("entry", {"dealer": "M. Knoedler & Co.", "entry_key": "K-1", "title": "Madame", "entry_year": 1946, "cited_text": "Stock Book 5", "page_image_url": "http://hdl.handle.net/x"}, "ledger_entry")]),
        doc("photo_link", "munich:769", "photo-link:Q1:769", [value("link", {"qid": "Q1", "number_verbatim": "769", "label": F.PHOTO_LINK_LABEL, "match_score": "0.9", "score_group": "above",
                                                                            "read_numbers": '["769"]', "reader_sample": "s", "front_path": "nara/f.jpg", "back_path": "nara/b.jpg", "image_licence": NARA}, "photo_link")]),
    ]


def row(view, entity, version, outcome, reason, rests=None):
    return (f"x:{view}", "s", {"outcome": outcome, "reason": reason, "s_entity": entity, "s_version": version, "plug": {"rests_at": rests or {}}})


ROWS = [row("mnr-number-agrees", "notice:MNR00234", "pop:MNR00234", "finding", "the number read as the notice's depot number is not the one Wikidata states"),
        row("number-size", "munich:769", "wikidata:Q1:769", "pass", "a card's size fits", {"a": ["munich:769", "card:11", "card", "card"]}),
        row("war-gap", "museum:nga:1", "catalogue:1", "could_not_check", "plugin war_gap: an undated step may fill the gap")]
FINDINGS = {"generation": GEN, "findings": [{"id": "number-MNR00234", "check": "mnr-number-agrees", "artifact": "MNR00234", "sides": [
    {"label": "French MNR notice", "ref": "MNR 234", "cards": [{"naid": "20"}], "others": [{"ref": "Q2"}]},
    {"label": "Wikidata", "ref": "Q1", "cards": [{"naid": "11"}], "others": []}]}]}
PAGES = {"MNR00234": {"Titre": ["Portrait du prince"], "Historique": ["Acheté par Dietrich en 1941."], "Autres numéros": ["2225 : numéro du musée de Linz.\n1758 : numéro du Central Collecting Point de Munich."],
                      "Anciennes attributions": ["Winterhalter Franz Xaver"], "Marques": ["Au crayon bleu \"769\""], "Avertissement": ["Linz 9999 ne compte pas"],
                      "Contactez-nousEnvoyer un courriel": ["x"], "Producteur": ["MNR", "MNR"]}}
CARDS = [card("11", "769 Aussee 678", "Portrait of Prince Adalbert", "Measurements: 104,5 X 132\nWeight:\nLinz 2225/996"), card("20", "1758 Aussee 1557", "Landscape with Castle"),
         {"naid": 5, "series": "munich_photos", "title_verbatim": "Photo", "images": []}, {"naid": 6, "series": "munich_linz", "title_verbatim": "Microfilm target", "images": []},
         {**card("30", "99", "Elsewhere"), "images": [{"object_id": "1", "download_url": "https://example.org/a.jpg"}]}]


@pytest.fixture()
def built(tmp_path):
    root = tmp_path / "data"
    for name in ("commons/a.jpg", "commons/b.jpg", "nara/f.jpg", "nara/b.jpg"):
        path = root / "images" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
    folder = tmp_path / "folder"
    (folder / "images").mkdir(parents=True)
    images = F.Images(root, folder)
    out, summary, finding_rows = X.build(ROWS, versions(), CARDS, PAGES, images, FINDINGS)
    return out, summary, finding_rows, folder


def numbers(record, kind):
    return {(n["verbatim"], n["how"]) for n in record["numbers"] if n["kind"] == kind}


def test_each_kind_of_record_is_kept_and_targets_and_photo_frames_are_not(built):
    out, summary, _rows, _folder = built
    assert {k["kind"]: k["count"] for k in summary["kinds"]} == {"card": 3, "notice": 1, "wikidata": 2, "museum": 1, "ledger": 1, "photo": 1, "sale": 0, "sale_lot": 0}
    assert summary["cards"] == {"cards_kept": 3, "cards_left_out": 2}


def test_a_real_card_titled_microfilm_target_is_kept_and_a_real_target_is_not():
    out = X.Output()
    real = {"naid": 167596873, "series": "munich_accessions", "title_verbatim": "Microfilm target", "subject_verbatim": None, "images": [
        {"extracted_text": "Classification Paintings\nProperty Card Art\nSubject:"}, {"extracted_text": "History and Ownership:\nacquired via Muehlmann"}]}
    target = {"naid": 7, "series": "munich_accessions", "title_verbatim": "Microfilm target", "images": [{"extracted_text": "NATIONAL ARCHIVES AND RECORDS ADMINISTRATION\nMicrofilm Publication M1946"}]}
    assert X.add_card(out, real) and not X.add_card(out, target)
    assert out.records["card:167596873"]["title"] == "Card 167596873" and "card:7" not in out.records


def test_a_card_keeps_its_fields_and_shows_images_from_the_national_archives(built):
    out, *_ = built
    record = out.records["card:11"]
    assert {"label": "Card number", "value": "769 Aussee 678"} in record["fields"]
    assert [i["url"] for i in record["images"]] == [NARA_URL + "1.jpg", NARA_URL + "2.jpg"]
    assert all(i["rights"] == F.NARA_RIGHTS for i in record["images"])
    assert record["size"] == [[104.5, 132.0]]
    assert record["source"]["url"] == "https://catalog.archives.gov/id/11"


def test_each_number_says_how_it_was_read(built):
    out, *_ = built
    assert numbers(out.records["card:11"], "munich") == {("769 Aussee 678", "stated")}
    assert numbers(out.records["card:11"], "linz") == {("2225/996", "machine")}
    notice = out.records["notice:MNR00234"]
    assert numbers(notice, "munich") == {("1758", "extracted")}
    assert numbers(notice, "other") == {("2225", "extracted")}  # not tied to the depot, so it is no Munich number
    assert numbers(notice, "linz") == {("2225", "stated")}
    assert numbers(notice, "mnr") == {("MNR 234", "stated")}
    assert numbers(out.records["wikidata:Q1"], "mnr") == {("MNR00234", "stated")}
    assert {n["how"] for n in out.records["photo:Q1-769"]["numbers"]} == {"link"}
    assert out.records["photo:Q1-769"]["compare"]["link"] == [F.PHOTO_LINK_LABEL]


def test_a_notice_keeps_every_field_once_and_drops_only_the_page_furniture(built):
    out, *_ = built
    labels = [f["label"] for f in out.records["notice:MNR00234"]["fields"]]
    assert labels.count("Producteur") == 1 and "Marques" in labels and "Avertissement" in labels
    assert "Contactez-nousEnvoyer un courriel" not in labels
    # The ministry's warning is shown but never read for numbers.
    assert "9999" not in {n["norm"] for n in out.records["notice:MNR00234"]["numbers"]}


def test_a_rights_held_image_is_left_out_and_said_so(built):
    out, summary, _rows, folder = built
    assert out.records["wikidata:Q2"]["images"] == []
    assert out.records["wikidata:Q2"]["image_note"] == F.LEFT_OUT_IMAGE
    assert summary["images_left_out"] == {"CC BY-SA 4.0": 1}
    assert out.records["notice:MNR00234"]["images"] == [] and "rights-held" in out.records["notice:MNR00234"]["image_note"]
    assert len(list((folder / "images").iterdir())) == 3


def test_museum_chain_shows_a_gap_and_the_undated_step_that_may_fill_it():
    events = [{"sequence": 1, "start_year": 1920, "end_year": 1933, "text_verbatim": "a"}, {"sequence": 2, "text_verbatim": "b"},
              {"sequence": 3, "start_year": 1946, "end_year": 1946, "text_verbatim": "c", "uncertain": True}]
    entries = X.chain_from_steps(events, "the museum")["entries"]
    assert [("gap" if "gap" in e else e["step"]["text"]) for e in entries] == ["a", "b", "gap", "c"]
    assert entries[2]["gap"] == {"from": 1933, "to": 1946, "years": 13, "undated_between": 1}
    assert entries[3]["step"]["uncertain"] and entries[3]["step"]["rests_on"] == "the museum"


def test_steps_out_of_order_read_forward_and_adjoining_years_are_no_gap():
    events = [{"sequence": 1, "start_year": 1950, "text_verbatim": "late"}, {"sequence": 2, "start_year": 1940, "end_year": 1949, "text_verbatim": "early"}]
    entries = X.chain_from_steps(events, "m")["entries"]
    assert [e["step"]["text"] for e in entries] == ["early", "late"]


def test_what_the_reader_could_not_read_is_not_shown_as_a_kind_of_step():
    events = [{"sequence": 1, "start_year": 1920, "text_verbatim": "noget skete", "event_type": "unread"},
              {"sequence": 2, "start_year": 1921, "text_verbatim": "Ph. Weilbach", "event_type": "holding"},
              {"sequence": 3, "start_year": 1950, "text_verbatim": "sale, Paris", "event_type": "sale"}]
    assert [e["step"]["event"] for e in X.chain_from_steps(events, "m")["entries"] if "step" in e] == [None, None, "sale"]


def test_notice_chain_is_the_dated_sentences_labelled_as_such():
    chain = X.chain_from_history("Acheté en 1941, revendu en 1942.\n\nSans date ici.\nAttribué en 1950.", "The notice's Historique")
    assert chain["kind"] == "sentences" and "not parsed" in chain["label"]
    assert [e["step"]["date"] if "step" in e else "gap" for e in chain["entries"]] == ["1941 to 1942", "gap", "1950"]
    assert X.chain_from_history("Sans date.", "x") is None


def test_initials_do_not_cut_a_sentence_of_a_notice():
    chain = X.chain_from_history("Le tableau est acheté à «G. M.» (seules les initiales) par Lemmers le 7 juillet 1941. Attribué en 1950.", "x")
    assert chain["entries"][0]["step"]["text"].startswith("Le tableau est acheté à «G. M.»")


def test_a_footnote_mark_after_linz_is_no_number():
    found = X.linz_of_notice({"Historique": ["revendu au musée de Linz (1). Puis Linz (numéro 2225) et Linz 2837."]})
    assert sorted(n["verbatim"] for n in found) == ["2225", "2837"]


def test_a_number_the_text_calls_a_number_is_no_year():
    chain = X.chain_from_history("Enregistré sous le numéro 1818 en mai 1941.", "x")
    assert chain["entries"][0]["step"]["year"] == 1941


def test_a_jdp_reference_keeps_its_digits_and_wikidatas_database_number_stays_apart():
    assert X.norm("jdp", "JDP-0068") == "68"
    assert X.norm("mnr", "MNR00234") == "234" == X.norm("mnr", "MNR 234")


def test_a_museum_page_is_linked_only_where_its_address_is_known():
    assert X.museum_page("museum:aic:9", "1887.232") == "https://www.artic.edu/artworks/9"
    assert X.museum_page("museum:cleveland:148966", "1977.123") == "https://www.clevelandart.org/art/1977.123"
    assert X.museum_page("museum:nga:1", "1943.1") is None


def test_sizes_are_read_only_when_plainly_a_pair():
    assert X.card_size("Measurements: 104,5 X 132\nWeight") == [104.5, 132.0]
    assert X.card_size("Measurements: 10 x 12 in\nWeight") is None
    assert X.card_size("no field") is None
    assert X.notice_size("H. 1,31 ; La. 1,04 m.") == [131.0, 104.0]
    assert X.notice_size("H. 54 ; La. 40 cm") == [54.0, 40.0]
    assert X.notice_size("H. 1,16 m. La. 1,00 m.") == [116.0, 100.0]
    assert X.notice_size("82,7 x 121,5 cm") == [82.7, 121.5]
    assert X.notice_size("H. 0,38 ; La. 46 m.") is None
    assert X.notice_size("H. 0,73 ; La. 073 m.") is None


def test_checks_land_on_their_records_and_the_cards_they_rest_on(built):
    out, *_ = built
    assert out.records["notice:MNR00234"]["checks"][0]["finding"] == "number-MNR00234"
    assert out.records["wikidata:Q1"]["checks"][0]["outcome"] == "pass"
    on_card = out.records["card:11"]["checks"][0]
    assert on_card["on"] == "wikidata:Q1" and on_card["outcome"] == "pass"
    assert out.records["museum:nga:1"]["checks"][0]["outcome"] == "could_not_check"


def test_a_finding_lists_its_records_in_order(built):
    _out, _summary, rows, _folder = built
    assert [r for f, r, _i in rows if f == "number-MNR00234"] == ["notice:MNR00234", "card:20", "wikidata:Q2", "wikidata:Q1", "card:11"]


@pytest.mark.parametrize("key", sorted(F.FORBIDDEN_KEYS))
def test_a_forbidden_key_is_refused(built, key):
    out, *_ = built
    out.records["card:11"]["fields"].append({key: "0.9"})
    with pytest.raises(SystemExit, match="must not reach"):
        X.check_clean(out)


def test_an_image_from_elsewhere_or_without_a_right_is_refused(built):
    out, *_ = built
    out.records["card:11"]["images"].append({"url": "https://example.org/x.jpg", "rights": F.NARA_RIGHTS})
    with pytest.raises(SystemExit, match="from elsewhere"):
        X.check_clean(out)
    out.records["card:11"]["images"][-1] = {"url": NARA_URL, "rights": "All rights reserved"}
    with pytest.raises(SystemExit, match="image rights"):
        X.check_clean(out)


def test_an_image_url_outside_the_archives_never_reaches_a_card(built):
    out, *_ = built
    assert out.records["card:30"]["images"] == []


NAMED = "This record names someone on the 1945-46 US Art Looting Investigation Unit list. This is a lead for a researcher, not evidence of wrongdoing or looting."
NOT_NAMED = "No listed name was found with supporting context. This does not clear the record."
CITED = "ALIU Final Report, 1 May 1946, Part V, Biographical Index of Individuals Involved in Art Looting, A. Germany and Austria, pp. 17-85"
OWN = "ownership"


def mention(no, name, matched, sentence, **more):
    return value(f"m{no}", {"mention_no": str(no), "name_id": "aliu-0005", "listed_name": name, "role": "dealer", "citation": CITED, "matched_text": matched, "basis": "forename",
                            "sentence_verbatim": sentence, "found_in": "step 2", "period": "1933-1945", "persecuted": False, **more}, "dealer_mention")


def owned(kind, ref, *mentions):
    return doc("ownership_record", f"ownership:{kind}:{ref}", OWN, [value("record", {"record_kind": kind, "ref": ref, "has_text": True}, "ownership_record"), *mentions])


def dealer(kind, ref, outcome, reason, *positions):
    entity = f"ownership:{kind}:{ref}"
    return row("dealer-named", entity, OWN, outcome, reason, {p: [entity, OWN, p, "value"] for p in positions})


NAME_DOCS = [owned("museum", "nga:1", mention(0, "Haberstock, Karl", "Karl Haberstock", "sold by Karl Haberstock, Berlin, 1938"),
                   mention(1, "Bachstitz, Kurt Walter", "Kurt Bachstitz", "bought from Kurt Bachstitz, 1932", name_id="aliu-0010"),
                   mention(2, "Levy, Mlle", "Levy", "sold to Levy", basis="surname_only")),
             owned("card", "11", mention(0, "Dietrich, Frau Maria Almas", "Maria Almas", "bought through Maria Almas")),
             owned("notice", "MNR00234"),
             owned("ledger", "K-1856~3c2008ae", mention(0, "Goudstikker, Jacques", "J. Goudstikker", "J. Goudstikker, Amsterdam", name_id="aliu-0937")),
             owned("ledger", "K-1856~656bf2f9", mention(0, "Bachstitz, Kurt Walter", "K.W. Bachstitz", "K.W. Bachstitz, The Hague", name_id="aliu-0010")),
             owned("ledger", "K-2")]
NAME_ROWS = [dealer("museum", "nga:1", "finding", NAMED, "m0", "m1"), dealer("card", "11", "finding", NAMED, "m0"), dealer("notice", "MNR00234", "pass", NOT_NAMED),
             dealer("ledger", "K-1856~3c2008ae", "finding", NAMED, "m0"), dealer("ledger", "K-1856~656bf2f9", "finding", NAMED, "m0"),
             dealer("ledger", "K-2", "could_not_check", "plugin dealer_named: no ownership text to read")]
LEDGER = {"K-1856~3c2008ae": {"pi_record_no": "K-1856", "dealer": "M. Knoedler & Co.", "title": "Morning", "stock_book_no": "3", "page_number": "112", "row_number": "26", "artist_names": ["Corot"],
                              "entry_date_year": "1880", "page_image_url": "http://hdl.handle.net/1"},
          "K-1856~656bf2f9": {"pi_record_no": "K-1856", "dealer": "M. Knoedler & Co.", "title": "Mass. Coast", "stock_book_no": "4", "page_number": "37", "row_number": "1"}}


@pytest.fixture()
def named(tmp_path):
    (tmp_path / "images").mkdir()
    out, summary, finding_rows = X.build(ROWS + NAME_ROWS, versions() + NAME_DOCS, CARDS, PAGES, F.Images(tmp_path, None), FINDINGS, LEDGER)
    return out, summary, finding_rows


def dealer_check(out, rid):
    return next(c for c in out.records[rid]["checks"] if c["check"] == "dealer-named")


def test_a_record_that_names_someone_shows_each_name_with_its_sentence_the_persecuted_first(named):
    out, summary, _ = named
    check = dealer_check(out, "museum:nga:1")
    assert check["outcome"] == "finding" and "not evidence of wrongdoing or looting" in check["reason"]
    assert [m["name"] for m in check["mentions"]] == ["Bachstitz, Kurt Walter", "Haberstock, Karl"]
    first = check["mentions"][0]
    assert first["persecuted"] and first["mark"] == X.PERSECUTED_MARK and first["sentence"] == "bought from Kurt Bachstitz, 1932"
    assert not check["mentions"][1]["persecuted"] and "mark" not in check["mentions"][1]
    assert summary["checks"]["records_naming_someone"] == 4
    assert summary["checks"]["names_marked_persecuted"] == 3 and summary["checks"]["records_with_a_persecuted_mark"] == 3


def test_a_surname_alone_never_reaches_a_record(named):
    out, *_ = named
    assert "Levy, Mlle" not in json.dumps(out.records["museum:nga:1"]["checks"])


def test_every_kind_of_record_takes_its_outcome(named):
    out, *_ = named
    assert dealer_check(out, "card:11")["mentions"][0]["name"] == "Dietrich, Frau Maria Almas"
    assert dealer_check(out, "notice:MNR00234")["outcome"] == "pass"
    assert dealer_check(out, "notice:MNR00234")["name"] == F.RECORD_ONLY["dealer-named"]


def test_a_ledger_entry_no_museum_cites_gets_a_record_when_it_names_someone(named):
    out, summary, _ = named
    a, b = out.records["ledger:K-1856~3c2008ae"], out.records["ledger:K-1856~656bf2f9"]
    assert a["title"] == "Morning" and b["title"] == "Mass. Coast"
    assert a["source"]["ref"] == "K-1856, stock book 3, page 112, row 26" and {n["verbatim"] for n in a["numbers"]} == {"K-1856"}
    assert b["source"]["ref"] == "K-1856, stock book 4, page 37, row 1"
    words = {f["label"]: f["value"] for f in a["fields"]}
    assert words["Where in the ledger"] == "stock book 3, page 112, row 26"
    assert "gives the number K-1856 to more than one stock book entry" in words["Shared number"] and "stock book 3, page 112" in words["Shared number"]
    assert dealer_check(out, "ledger:K-1856~656bf2f9")["mentions"][0]["persecuted"]
    assert "ledger:K-2" not in out.records and summary["checks"]["not_on_a_record"] == 1


def test_a_name_never_reads_as_an_accusation(named):
    out, *_ = named
    text = json.dumps([r["checks"] for r in out.records.values()], ensure_ascii=False)
    assert "Involved in Art Looting" not in text and "A. Germany and Austria, pp. 17-85" in text
    assert not X.CHARGE.search(text.replace("Art Looting Investigation Unit", ""))
    check = dealer_check(out, "museum:nga:1")
    assert check["finding"] is None
    check["mentions"][1]["citation"] = CITED
    with pytest.raises(SystemExit, match="accusation"):
        X.check_clean(out)


def test_the_export_refuses_a_lost_mark_or_a_lost_lead(named):
    out, *_ = named
    check = dealer_check(out, "museum:nga:1")
    check["mentions"][0].pop("mark")
    with pytest.raises(SystemExit, match="without its mark"):
        X.check_clean(out)
    check["mentions"][0]["mark"] = X.PERSECUTED_MARK
    check["reason"] = "This record names someone."
    with pytest.raises(SystemExit, match="that it is a lead"):
        X.check_clean(out)


def test_a_name_with_no_record_or_no_row_stops_the_export(tmp_path):
    images = F.Images(tmp_path, None)
    (tmp_path / "images").mkdir()
    with pytest.raises(SystemExit, match="not in the ledger file"):
        X.build(NAME_ROWS, versions() + NAME_DOCS, CARDS, PAGES, images, FINDINGS, {})
    with pytest.raises(SystemExit, match="did not read"):
        X.build(NAME_ROWS, versions(), CARDS, PAGES, images, FINDINGS, LEDGER)
    with pytest.raises(SystemExit, match="not in this file"):
        X.build([dealer("card", "404", "finding", NAMED, "m0")], versions() + [owned("card", "404", mention(0, "A", "A", "A"))], CARDS, PAGES, images, FINDINGS, LEDGER)
    with pytest.raises(SystemExit, match="with no name"):
        X.build([dealer("card", "11", "finding", NAMED)], versions(), CARDS, PAGES, images, FINDINGS, LEDGER)


def test_gurlitts_mark_says_both_things_and_cites_his_entry():
    mark = X.mention_view({"listed_name": "Gurlitt, Hildebrandt", "name_id": "aliu-0153", "persecuted": True})["mark"]
    assert "calls him partly Jewish" in mark and "difficulties with the Party" in mark and "persecuted" not in mark
    assert "dealt for the Linz museum" in mark and "chief official Paris agents for Linz, 1943-45" in mark
    assert mark.endswith("Source: ALIU Final Report, 1 May 1946, Part V, A. Germany and Austria, pp. 17-85.")
    assert not X.CLEARS.search(mark) and "Involved in Art Looting" not in mark


def test_goudstikkers_mark_says_what_his_entry_says_and_not_the_general_words():
    mark = X.mention_view({"listed_name": "Goudstikker, J (deceased)", "name_id": "aliu-0937", "persecuted": True})["mark"]
    assert "killed while escaping from Holland" in mark and "taken over by Alois Miedl" in mark
    assert mark != X.PERSECUTED_MARK and "Jewish" not in mark


def test_no_mark_clears_anyone_and_the_generic_mark_says_only_that_a_name_is_a_lead():
    assert "lead, not a finding about their conduct" in X.PERSECUTED_MARK
    for mark in X.persecuted_marks().values():
        assert not X.CLEARS.search(mark)
    noted = [m for m in X.persecuted_marks().values() if m != X.PERSECUTED_MARK]
    assert len(noted) == 23 and all(m.startswith("The 1945-46 report ") and X.NOTE_TAIL in m and " Source: ALIU Final Report" in m for m in noted)


@pytest.mark.parametrize("entry, name", [("aliu-0256", "Lange, Hans W"), ("aliu-0538", "Benier"), ("aliu-0573", "Cailleux, Paul"), ("aliu-0612", "Dubourg, Jacques"), ("aliu-0913", "Buitenweg"),
                                         ("aliu-0950", "Jansen, J"), ("aliu-0964", "Mak, A"), ("aliu-1004", "Wiedt, Herbert"), ("aliu-1087", "Buchholz, Karl")])
def test_an_entry_the_report_does_not_record_as_persecuted_has_no_mark_even_from_an_older_run(entry, name):
    seen = X.mention_view({"listed_name": name, "name_id": entry, "persecuted": True})
    assert not seen["persecuted"] and "mark" not in seen


def test_a_name_not_on_the_list_stops_the_export():
    with pytest.raises(SystemExit, match="not on the list"):
        X.mention_view({"listed_name": "Nobody", "name_id": "aliu-9999", "persecuted": True})


def test_an_unflagged_refugee_entry_found_in_review_now_has_its_mark():
    mark = X.mention_view({"listed_name": "Cramer, Gustav", "name_id": "aliu-0919", "persecuted": False})["mark"]
    assert "refugee in Holland" in mark and "in touch with Hofer" in mark


def test_the_export_refuses_a_mark_that_clears_someone(named):
    out, *_ = named
    mention_ = dealer_check(out, "museum:nga:1")["mentions"][0]
    mention_["mark"] = "The report records this firm. Being named here does not mean they took part in looting."
    with pytest.raises(SystemExit):
        X.check_clean(out)
    X.persecuted_marks.cache_clear()
    original = X.persecuted_marks
    try:
        X.persecuted_marks = lambda: {"aliu-0010": mention_["mark"]}
        with pytest.raises(SystemExit, match="clears someone"):
            X.check_clean(out)
    finally:
        X.persecuted_marks = original


def test_every_persecuted_entry_on_the_real_list_keeps_its_mark(tmp_path):
    (tmp_path / "images").mkdir()
    listed = yaml.safe_load((Path(F.__file__).parent / "reference" / "aliu_biographical_index.yaml").read_text(encoding="utf-8"))
    entries = [e for e in listed["entries"] if e.get("persecuted") and e.get("match", True)]
    assert len(entries) == 32 and sum(1 for e in entries if e.get("persecuted_note")) == 23
    source = listed["source"]
    docs = [owned("card", "11", *[mention(i, e["name"], e["name"], f"named {e['name']}", name_id=e["id"], citation=f"{source}, {e['section']}, pp. {e['pages']}", role=e["role"]) for i, e in enumerate(entries)])]
    out, summary, _ = X.build([dealer("card", "11", "finding", NAMED, *[f"m{i}" for i in range(len(entries))])], versions() + docs, CARDS, PAGES, F.Images(tmp_path, None), FINDINGS)
    shown = dealer_check(out, "card:11")["mentions"]
    assert len(shown) == 32 and all(m["mark"] == X.persecuted_marks()[e["id"]] for e, m in zip(sorted(entries, key=lambda e: e["name"]), shown))
    assert summary["checks"]["names_marked_persecuted"] == 32


def test_a_ledger_field_the_entry_lacks_is_left_unsaid():
    out = X.Output()
    entity = "ownership:ledger:K-1~a"
    X.named_ledger_records(out, [row("dealer-named", entity, OWN, "finding", NAMED)], {"K-1~a": {"pi_record_no": "K-1", "title": "T", "stock_book_no": "3"}})
    assert out.records["ledger:K-1~a"]["source"]["ref"] == "K-1, stock book 3"
    assert "None" not in json.dumps(out.records["ledger:K-1~a"]["fields"])
    X.named_ledger_records(out, [row("dealer-named", "ownership:ledger:K-2~b", OWN, "finding", NAMED)], {"K-2~b": {"pi_record_no": "K-2", "title": "T"}})
    assert out.records["ledger:K-2~b"]["source"]["ref"] == "K-2, K-2~b"


def test_the_ledger_file_is_read_under_the_references_the_ownership_records_use(tmp_path):
    rows = [{"subtype": "stock_book_entry", "key": "K-1856~a", "attrs": {"pi_record_no": "K-1856", "pi_record_no_repeated": True, "title": "One"}},
            {"subtype": "stock_book_entry", "key": "K-1856~b", "attrs": {"pi_record_no": "K-1856", "pi_record_no_repeated": True, "title": "Two"}},
            {"subtype": "stock_book_entry", "key": "K-2", "attrs": {"pi_record_no": "K-2", "title": "Three"}}, {"subtype": "person", "key": "p", "attrs": {}}]
    path = tmp_path / "laptop/sources-mosaic/out/records/knoedler.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    assert {ref: a["title"] for ref, a in X.read_ledger(tmp_path).items()} == {"K-1856~a": "One", "K-1856~b": "Two", "K-2": "Three"}


def test_a_name_can_be_found_and_a_cc_by_image_is_no_thumbnail(named, tmp_path):
    out, summary, rows = named
    credited = {"file": "a.jpg", "rights": "CC BY 3.0", "source": "s", "caption": "c", "credit": "Sailko", "source_url": "u", "licence_url": "l", "change": "Reduced in size."}
    out.records["wikidata:Q2"]["images"] = [credited]
    X.check_clean(out)
    path = tmp_path / "records.sqlite"
    X.write(out, path, generation=GEN, code="abc", counts=summary, finding_rows=rows)
    db = sqlite3.connect(path)
    assert {r[0] for r in db.execute("select record_id from search where search match 'goudstikker'")} == {"ledger:K-1856~3c2008ae"}
    people = db.execute("select people from search where record_id = 'museum:nga:1'").fetchone()[0]
    assert "Bachstitz, Kurt Walter (see the mark on this record)" in people and "Haberstock, Karl" in people and "Haberstock, Karl (" not in people
    assert db.execute("select thumb from records where id = 'wikidata:Q2'").fetchone()[0] is None
    body = json.loads(db.execute("select body from records where id = 'wikidata:Q2'").fetchone()[0])
    assert body["images"][0]["credit"] == "Sailko"


def test_no_score_or_model_reading_reaches_the_file(built, tmp_path):
    out, summary, rows, _folder = built
    path = tmp_path / "records.sqlite"
    X.write(out, path, generation=GEN, code="abc", counts=summary, finding_rows=rows)
    db = sqlite3.connect(path)
    bodies = " ".join(r[0] for r in db.execute("select body from records"))
    assert not any(word in bodies for word in ("match_score", "read_numbers", "reader_sample", "score_group", "0.9"))
    assert db.execute("select label from confirmed where kind = 'photo'").fetchone()[0] == F.PHOTO_LINK_LABEL
    assert db.execute("select count(*) from search where search match 'dietrich'").fetchone()[0] == 1
    assert json.loads(db.execute("select value from meta where key = 'counts'").fetchone()[0])["kinds"][0]["kind"] == "card"


def test_a_munich_photograph_is_a_record_with_its_held_frames_and_states_its_reference_as_the_munich_number(tmp_path):
    root = tmp_path / "data"
    for name in ("commons/a.jpg", "commons/b.jpg", "nara/f.jpg", "nara/b.jpg", "nara/munich_photos/288/901.jpg", "nara/munich_photos/288/902.jpg"):
        path = root / "images" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
    folder = tmp_path / "folder"
    (folder / "images").mkdir(parents=True)
    photo = {"naid": 7, "series": "munich_photos", "title_verbatim": "Photographs: Reference Number(s) 260-MP-4190", "photo_refs": ["4190"], "microfilm": "M1946", "roll": "288",
             "images": [{"object_id": "901", "download_url": "https://catalog.archives.gov/medialz/x/901.jpg"}, {"object_id": "902", "download_url": "https://catalog.archives.gov/medialz/x/902.jpg"},
                        {"object_id": "903", "download_url": "https://catalog.archives.gov/medialz/x/903.jpg"}]}      # the third frame is not held
    target = {"naid": 8, "series": "munich_photos", "title_verbatim": "Microfilm target", "photo_refs": [], "images": [{"object_id": "901", "download_url": "https://catalog.archives.gov/medialz/x/901.jpg"}]}
    out, summary, _rows = X.build(ROWS, versions(), [*CARDS, photo, target], PAGES, F.Images(root, folder), FINDINGS)
    assert summary["cards"] == {"cards_kept": 3, "photographs_kept": 1, "cards_left_out": 3}
    record = out.records["photo:naid-7"]
    assert record["kind"] == "photo" and record["title"] == "Munich photograph 260-MP-4190" and record["artist"] is None
    assert numbers(record, "munich") == {("4190", "stated")} and numbers(record, "naid") == {("7", "stated")}
    assert next(n["sentence"] for n in record["numbers"] if n["kind"] == "munich").startswith("The National Archives files this photograph under reference number 260-MP-4190.")
    assert [i["caption"] for i in record["images"]] == ["Munich photograph 260-MP-4190, image 1 of 3", "Munich photograph 260-MP-4190, image 2 of 3"]
    assert all(i["rights"] == F.NARA_RIGHTS and (folder / "images" / i["file"]).is_file() for i in record["images"])
    assert record["source"] == {"name": "National Archives", "ref": "Munich photograph 260-MP-4190", "url": "https://catalog.archives.gov/id/7"}
    assert "photo:naid-8" not in out.records and "photo:naid-5" not in out.records      # a target, and a record with no held frame
