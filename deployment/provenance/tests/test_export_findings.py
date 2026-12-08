"""The findings export: small real-shaped rows, no database. It needs no OKG, so it also runs in the root environment."""
import json

import pytest

from tests import _paths  # noqa: F401
import export_findings as X

GEN = "okg:provenance:branch:default:gen:20261106T171634534681Z:e54c68b9f889"


def card(naid, number, subject, **more):
    return {"naid": naid, "series": "munich_accessions", "card_number_verbatim": number, "match_kind": "exact", "subject_verbatim": subject,
            "classification_verbatim": "Paintings", "card_text": "\nProperty Card\n", "image_paths": "[]", **more}


def doc(kind, entity, version, values):
    return {"doc_kind": kind, "entity": entity, "family": version, "version": version, "values": values}


def value(key, payload, name=None):
    return {"key": key, "name": name or key, "payload": payload}


def item(qid, number, title, **more):
    return {"qid": qid, "number_verbatim": number, "title": title, "object_type": "painting", "creator_name": '["Franz Krüger"]', **more}


def versions():
    return [
        doc("french_notice", "notice:MNR00234", "pop:MNR00234", [
            value("notice", {"ref": "MNR00234", "title": "Portrait du prince", "inventory_number": "MNR 234", "artist_verbatim": "KRUGER Franz",
                             "collection": "mnr", "provenance_verbatim": "Le tableau est enregistré."}),
            value("n0", {"number": "1758", "names_depot": True, "sentence_verbatim": "1758 : numéro du Central Collecting Point de Munich.", "found_in": "Autres numéros"}, "notice_number"),
            value("n1", {"number": "2225", "names_depot": False, "sentence_verbatim": "musée de Linz (numéro 2225)", "found_in": "Historique"}, "notice_number")]),
        doc("mnr_statement", "notice:MNR00234", "wikidata:Q1:769", [value("statement", {"number_verbatim": "769", "qid": "Q1", "ref": "MNR00234"})]),
        doc("stated_number", "munich:769", "wikidata:Q1:769", [value("item", item("Q1", "769", "Portrait d'amiral", image_path="commons/a.jpg", image_licence="Public domain",
                                                                                 heights_cm='["132"]', widths_cm='["104"]'))]),
        doc("stated_number", "munich:1758", "wikidata:Q2:1758", [value("item", item("Q2", "1758", "Landschaft", image_path="commons/b.jpg", image_licence="CC BY-SA 4.0"))]),
        doc("property_card", "munich:1758", "card:10", [value("card", card("10", "1758 Aussee", "Landscape with Castle",
                                                                            image_paths='["nara/c.jpg"]', image_licence="US National Archives catalogue; use restriction not stated in the row read"))]),
        doc("property_card", "munich:769", "card:11", [value("card", card("11", "769 Aussee", "Portrait of Prince", height_cm="216", width_cm="90", size_verbatim="216 x 90"))]),
        doc("museum_painting", "museum:nga:1", "catalogue:1", [
            value("painting", {"title": "Madame", "institution": "A museum", "artist_names": '["Ingres"]', "provenance_verbatim": "x"}),
            value("ev1", {"sequence": 1, "start_year": 1935, "end_year": 1935, "text_verbatim": "sold 1935 to a dealer", "date_qualifier": "year"}, "ownership_event"),
            value("ev2", {"sequence": 2, "start_year": 1945, "end_year": 1945, "text_verbatim": "sold 1945", "date_qualifier": "year"}, "ownership_event")]),
        doc("photo_link", "munich:769", "photo-link:Q1:769", [value("link", {"qid": "Q1", "number_verbatim": "769", "label": X.PHOTO_LINK_LABEL, "match_score": "0.9", "score_group": "above",
                                                                             "read_numbers": '["769"]', "reader_sample": "s", "front_path": "nara/f.jpg", "back_path": "nara/g.jpg",
                                                                             "image_licence": "US National Archives catalogue; use restriction not stated in the row read"})]),
        doc("read_summary", "summary", "summary", [value("counts", {"stated_number": 2}, "read_counts")]),
    ]


def row(check, outcome, reason, entity, version, **plug):
    return (f"wartime_provenance:{check}", [], {"outcome": outcome, "reason": reason, "s_entity": entity, "s_version": version, "plug": plug})


def rows():
    return [
        row("mnr-number-agrees", "finding", "the number read as the notice's depot number is not the one Wikidata states", "notice:MNR00234", "pop:MNR00234"),
        row("number-size", "finding", "the sizes disagree beyond the tolerance", "munich:769", "wikidata:Q1:769", detail="item 104 x 132 cm; cards 90 x 216",
            rests_at={"c": ["munich:769", "card:11", "card", "value"]}),
        row("number-artist", "pass", "the artist's name is in a card's text", "munich:769", "wikidata:Q1:769"),
        row("number-object-kind", "could_not_check", "plugin object_kind: no kind on the item or its own cards", "munich:1758", "wikidata:Q2:1758"),
        row("war-gap", "finding", "the history leaves a break in 1933 to 1945", "museum:nga:1", "catalogue:1", detail="12 of the window uncovered, 10 of them unexplained: 1935 to 1945",
            rests_at={"a": ["museum:nga:1", "catalogue:1", "ev1", "value"]}),
        row("war-gap", "could_not_check", "out of scope: made from 1933 on, or acquired by 1945, or no making date", "museum:nga:2", "catalogue:2"),
        row("war-gap", "could_not_check", "an undated step may fill the gap", "museum:nga:3", "catalogue:3"),
    ]


@pytest.fixture()
def built(tmp_path):
    (tmp_path / "images" / "commons").mkdir(parents=True)
    (tmp_path / "images" / "nara").mkdir()
    for name in ("commons/a.jpg", "commons/b.jpg", "nara/c.jpg", "nara/f.jpg", "nara/g.jpg"):
        (tmp_path / "images" / name).write_bytes(name.encode())
    out = tmp_path / "out"
    (out / "images").mkdir(parents=True)
    images = X.Images(tmp_path, out)
    return X.build(rows(), versions(), images, generation=GEN), out


def test_every_row_lands_in_one_count_and_out_of_scope_is_apart(built):
    bundle, _ = built
    gap = next(c for c in bundle["checks"] if c["key"] == "war-gap")
    assert gap["counts"] == {"finding": 1, "pass": 0, "could_not_check": 1, "out_of_scope": 1}
    assert gap["asked"] == 2 and gap["decided"] == 1
    assert sum(sum(c["counts"].values()) for c in bundle["checks"]) == len(rows())


def test_only_findings_keep_detail(built):
    bundle, _ = built
    assert sorted(f["id"] for f in bundle["findings"]) == ["number-MNR00234", "size-Q1-769", "war-gap-nga-1"]
    assert {a["id"] for a in bundle["artifacts"]} == {"MNR00234", "Q1", "nga-1"}


def test_a_disagreement_keeps_each_sources_own_words_and_does_not_say_which_is_right(built):
    bundle, _ = built
    f = next(f for f in bundle["findings"] if f["id"] == "number-MNR00234")
    notice, wikidata = f["sides"]
    assert notice["says"] == "Munich number 1758" and wikidata["says"] == "Munich number 769"
    assert notice["quotes"][0]["text"] == "1758 : numéro du Central Collecting Point de Munich." and notice["quotes"][0]["lang"] == "fr"
    assert notice["cards"][0]["subject"] == "Landscape with Castle" and wikidata["cards"][0]["subject"] == "Portrait of Prince"
    assert "“Landscape with Castle”" in f["note"] and "“Portrait of Prince”" in f["note"]
    assert not any(word in (f["summary"] + f["note"]).lower() for word in ("wrong", "error", "correct", "looted"))


def test_no_match_score_or_model_read_number_reaches_the_file(built):
    bundle, _ = built
    text = json.dumps(bundle)
    for key in X.FORBIDDEN_KEYS:
        assert f'"{key}"' not in text
    link = bundle["photo_links"][0]
    assert link["label"] == "agrees with one blind model reader, no person checked"


def test_check_clean_refuses_a_score_a_rights_held_image_and_a_link_without_its_label(built):
    bundle, _ = built
    for spoil in ({"score": 0.9}, {"rights": "All rights reserved"}):
        bad = json.loads(json.dumps(bundle))
        bad["findings"][0]["sides"][0].update(spoil)
        with pytest.raises(SystemExit):
            X.check_clean(bad)
    bad = json.loads(json.dumps(bundle))
    bad["photo_links"][0]["label"] = "a match"
    with pytest.raises(SystemExit):
        X.check_clean(bad)


def test_images_are_copied_only_with_open_or_archive_rights(built, tmp_path):
    bundle, out = built
    text = json.dumps({k: bundle[k] for k in ("findings", "artifacts", "photo_links")})
    assert "CC BY" not in text
    assert bundle["images_left_out"] == {"CC BY-SA 4.0": 1}
    images = X.Images(tmp_path, None)
    assert images.add("commons/a.jpg", "CC BY 4.0", "x", "y") is None
    assert images.add("commons/a.jpg", None, "x", "y") is None
    assert images.add("../../etc/passwd", "Public domain", "x", "y") is None
    assert images.add("commons/a.jpg", "Public domain", "x", "y")["rights"] == "Public domain"
    names = {p.name for p in (out / "images").iterdir()}
    assert names and all(X.re.fullmatch(r"[0-9a-f]{24}\.jpg", n) for n in names)


SMK_MARK = "https://creativecommons.org/publicdomain/mark/1.0/"


def picture_root(tmp_path, *names):
    root = tmp_path / "data"
    for name in names:
        path = root / "images" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
    return root


def commons(root, name, path, licence):
    """A Commons file as the downloads list it: one row in a manifest, one in the licence records."""
    for key, row in (("manifests/commons.jsonl", {"id": f"commons:{name}", "out": path}), (X.COMMONS_RECORDS, {"file": name, "items": ["Q1"], "licence": licence})):
        target = root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as lines:
            lines.write(json.dumps(row) + "\n")


CC_BY_FILE = {"LicenseShortName": "CC BY 3.0", "LicenseUrl": "https://creativecommons.org/licenses/by/3.0", "Credit": '<span class="int-own-work" lang="en">Own work</span>',
              "Artist": '<a href="//commons.wikimedia.org/wiki/User:Sailko" title="User:Sailko">Sailko</a> &amp; a friend'}


def test_smk_public_domain_mark_is_allowed_by_its_exact_address(tmp_path):
    root = picture_root(tmp_path, "museums/smk/KMS1.jpg")
    images = X.Images(root, None)
    assert images.add("museums/smk/KMS1.jpg", SMK_MARK, "SMK", "t")["rights"] == "Public domain mark"
    assert X.Images(root, None).add("museums/smk/KMS1.jpg", SMK_MARK + "x", "SMK", "t") is None
    assert X.Images(root, None).add("museums/smk/KMS1.jpg", "https://creativecommons.org/licenses/by-nc/4.0/", "SMK", "t") is None


def test_a_cc_by_image_comes_with_its_credit_page_licence_and_the_change_made(tmp_path):
    root = picture_root(tmp_path, "commons/a.jpg")
    commons(root, "Due eremiti, bosco.JPG", "commons/a.jpg", CC_BY_FILE)
    image = X.Images(root, None).add("commons/a.jpg", "CC BY 3.0", "Wikimedia Commons", "t")
    assert image["rights"] == "CC BY 3.0"
    assert image["credit"] == "Sailko & a friend. Own work"
    assert image["source_url"] == "https://commons.wikimedia.org/wiki/File:Due_eremiti%2C_bosco.JPG"
    assert image["licence_url"] == "https://creativecommons.org/licenses/by/3.0"
    assert image["change"] == "Reduced in size."
    assert X.rights_fault(image) is None


def test_a_cc_by_image_keeps_its_photographer_when_commons_names_the_painter_as_artist(tmp_path):
    root = picture_root(tmp_path, "commons/a.jpg")
    commons(root, "a.jpg", "commons/a.jpg", {**CC_BY_FILE, "Artist": "<bdi>Lucas Cranach</bdi>", "Credit": "<p>posted to Flickr by Allie_Caulfield</p>"})
    assert X.Images(root, None).add("commons/a.jpg", "CC BY 3.0", "x", "t")["credit"] == "Lucas Cranach. posted to Flickr by Allie_Caulfield"


PAINTER_ONLY = {**CC_BY_FILE, "Artist": '<bdi><a href="https://en.wikipedia.org/wiki/en:Edgar_Degas"><span title="French artist">Edgar Degas</span></a></bdi>'}


@pytest.mark.parametrize("licence", [{}, {**CC_BY_FILE, "Artist": "", "Credit": "  "}, {**CC_BY_FILE, "LicenseUrl": ""}, {**CC_BY_FILE, "LicenseUrl": "https://creativecommons.org/licenses/by-sa/3.0"},
                                     PAINTER_ONLY, {**PAINTER_ONLY, "Credit": ""}, {**PAINTER_ONLY, "Credit": "Own work."}, {**PAINTER_ONLY, "Credit": "Self-photographed"},
                                     {**CC_BY_FILE, "Artist": '<a href="https://en.wikipedia.org/wiki/Degas">Degas</a>'}])
def test_a_cc_by_image_with_no_credit_held_is_left_out_and_counted(tmp_path, licence):
    root = picture_root(tmp_path, "commons/a.jpg")
    commons(root, "a.jpg", "commons/a.jpg", licence)
    images = X.Images(root, None)
    assert images.add("commons/a.jpg", "CC BY 3.0", "x", "t") is None
    assert images.left_out == {"CC BY 3.0, no credit held": 1}


@pytest.mark.parametrize("rights", ["CC BY-SA 4.0", "CC BY-SA 3.0", "CC BY-NC 4.0", "CC BY-ND 4.0", "CC BY-SA 2.0 fr", "FAL", "GFDL", "Attribution", "No restrictions",
                                    "Copyrighted free use", "cc by 4.0", "CC BY", None, ""])
def test_nothing_else_is_widened(tmp_path, rights):
    root = picture_root(tmp_path, "commons/a.jpg")
    commons(root, "a.jpg", "commons/a.jpg", CC_BY_FILE)
    assert X.Images(root, None).add("commons/a.jpg", rights, "x", "t") is None


@pytest.mark.parametrize("rights", ["Public domain", "CC0", SMK_MARK, "CC BY 3.0"])
def test_a_comparison_only_photo_stays_out_whatever_its_row_says(tmp_path, rights):
    root = picture_root(tmp_path, "pop/MNR00234.jpg")
    commons(root, "a.jpg", "pop/MNR00234.jpg", CC_BY_FILE)
    images = X.Images(root, None)
    assert images.add("pop/MNR00234.jpg", rights, "x", "t") is None
    assert images.add("commons/../pop/MNR00234.jpg", rights, "x", "t") is None
    assert images.left_out == {"comparison only": 2}


@pytest.mark.parametrize("image", [{"rights": "CC BY 3.0"}, {"rights": "CC BY 3.0", "credit": "x", "source_url": "u", "change": "c"}, {"rights": "CC BY-SA 4.0", "credit": "x", "source_url": "u", "licence_url": "l", "change": "c"}])
def test_check_clean_refuses_cc_by_without_its_credit_and_share_alike_with_one(built, image):
    bundle, _ = built
    bad = json.loads(json.dumps(bundle))
    bad["findings"][0]["sides"][0]["images"] = [image]
    with pytest.raises(SystemExit, match="refused"):
        X.check_clean(bad)


def test_the_export_names_no_partner_and_says_a_lead_is_not_a_verdict(built):
    bundle, _ = built
    words = json.dumps({k: bundle[k] for k in ("lead", "hand_read", "checks")}).lower()
    assert "not a verdict" in words
    assert not X.re.search(r"mosaic|concord|barberini|jdcrp|hpi\b|openai", words)


def test_a_reason_with_no_plain_words_stops_the_export():
    with pytest.raises(SystemExit):
        X.tally([("war-gap", {"outcome": "could_not_check", "reason": "a new reason"})])
    with pytest.raises(SystemExit):
        X.tally([("new-check", {"outcome": "pass", "reason": "the dates fit"})])


def test_a_step_not_read_counts_as_could_not_check_in_plain_words():
    counted = X.tally([("war-gap", {"outcome": "could_not_check", "reason": "plugin war_gap: a step beside the break could not be read"})])
    gap = next(c for c in counted if c["key"] == "war-gap")
    assert gap["counts"]["finding"] == 0 and gap["counts"]["could_not_check"] == 1
    assert gap["could_not_check"] == [{"reason": "The wording of a step beside the break could not be read", "count": 1}]


def test_a_sub_number_owns_only_the_cards_that_state_it():
    cards = [{"match_kind": "exact", "sub_number": "1", "sub_basis": "stated", "naid": 1}, {"match_kind": "exact", "sub_number": "2", "sub_basis": "stated", "naid": 2},
             {"match_kind": "exact", "sub_number": "1", "sub_basis": "depot_tail", "naid": 3}, {"match_kind": "range", "naid": 4}]
    assert [c["naid"] for c in X.own_cards("909/1", cards)] == [1]
    assert [c["naid"] for c in X.own_cards("909", cards)] == [1, 2, 3]
    assert [c["naid"] for c in X.own_cards("909", cards[3:])] == [4]
    assert X.own_cards("909/1", cards[3:]) == []


def test_a_renamed_field_on_a_photo_link_is_refused(built):
    bundle, _ = built
    bad = json.loads(json.dumps(bundle))
    bad["photo_links"][0]["similarity"] = 0.9
    with pytest.raises(SystemExit):
        X.check_clean(bad)


def test_out_of_scope_is_not_listed_among_the_reasons_it_could_not_check(built):
    bundle, _ = built
    gap = next(c for c in bundle["checks"] if c["key"] == "war-gap")
    assert [r["count"] for r in gap["could_not_check"]] == [1] and gap["out_of_scope_reason"].startswith("Outside the question")


def test_several_cards_are_not_described_by_the_first_alone():
    side = {"cards": [{"subject": "Tableware"}, {"subject": "Desk"}, {"subject": "Bowl"}, {"subject": "Spoon"}]}
    note = X.describe_mnr({"title": "Un tableau", "read": ["8802"], "stated": ["8002"], "sides": [{"cards": []}, side]})
    assert "No card with a subject is read under 8802." in note
    assert "The cards under 8002 describe “Tableware” and “Desk” and 2 more." in note


def test_words_for_dates_and_money():
    assert X.year_span("1947-1947") == "1947"
    assert X.year_span("1910-1912") == "1910 to 1912"
    assert X.year_span("1952-None") == "1952"
    assert X.amounts("7000", "$") == "$7,000"
    assert X.gap_spans("12 of the window uncovered, 10 of them unexplained: 1931 to 1934; 1937 to 1958") == [[1931, 1934], [1937, 1958]]


def test_a_check_not_shown_stops_nothing():
    assert "dealer-named" in X.NOT_SHOWN and "dealer-named" not in X.CHECKS
