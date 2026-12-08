"""The French loss list, the Dutch portal, and the loss-list check. Rows here are written for the
tests in the shape the sources use, and no record is copied into the repository."""
import collections
import gzip
import json

import pytest
import yaml

from tests import _paths
from tests.test_records import world

from okg.substrate.concord.packs import extract, parse_pack  # noqa: E402
from provenance_checks.loss_list_match import loss_list_match  # noqa: E402
from provenance_sources import dutch_portal, loss_match as lm, rbs_entries as rbs, records as rec  # noqa: E402

COUNTS = collections.Counter
PAGE = ("\n\f[page 60]\nPORTRAITS \t — IIOPTPETbI \t PORTRAITS \n"
        "*360 34.572 Félix Vallaton \t . \t . L'épouse de l'artiste, debout en chemise. \n(Photo)    \t Jean Bernheim Jeune \n"
        "*361 32.663  Diego Velasquez . \t . Portrait de l'artiste par lui-même. (Photo)  \t 35 X 29,5 Collection Schloss \n"
        "362 37.307 Portrait d'une fille blonde, vêtue de blanc, tenant un \nperroquet \t env  100X68 Mme Bernard Bisson \n"
        "363 32.086 Horace Vernet \t . Portrait du roi Murat. Esquisse  \t 35 X 30 Duc de Mouchy \n"
        "364 32.442 Horace Vernet (attribué à) Portrait de la nourrice  \t 55 X 45 M. Pecatte \n"
        "365 32.128 » \t » Portrait prétendu. Crayon \t  Idem \n"
        "367 . Paysage de neige et moulin \t \n"
        "— 40 — \n")
COLUMNS = ("\n\f[page 61]\nPORTRAITS \n383 \n384 \n33.674 \n32.656 \nAdolphe Willette \t . \nFranz Winterhalter . \n"
           ". \t Portrait de Steinlen \t \nPortrait du Comte de Paris \t \nM Gunzburger \nMme Macaire \n"
           "385 32.128 Rik Wouters \t Portrait du peintre \t 50 X 42 M. Simon Levy \n")


def volume(name="T_2"):
    return next(v for v in rbs.VOLUMES if v.name == name)


def entries(text, name="T_2"):
    counts = COUNTS()
    return list(rbs.read_volume(volume(name), text, counts)), counts


def by_number(found):
    return {e["number"]: e for e in found}


def test_a_row_keeps_its_volume_page_and_lines_and_splits_its_columns():
    found, _ = entries(PAGE)
    entry = by_number(found)["361"]
    assert entry["volume"] == "T_2" and entry["pdf_page"] == 60 and entry["printed_page"] == "40"
    assert entry["ref"] == "rbs:T_2:p60:361" and entry["photo_mark"] is True
    assert "Diego Velasquez" in entry["raw_text"] and entry["file_number"] == "32.663"
    assert entry["artist_verbatim"] == "Diego Velasquez" and entry["artist_basis"] == "stated"
    assert entry["title_verbatim"].startswith("Portrait de l'artiste") and entry["size_verbatim"] == "35 X 29,5"
    assert (entry["size_first_cm"], entry["size_second_cm"]) == ("35", "29.5")
    assert entry["reporter_verbatim"] == "Collection Schloss" and entry["parse_confidence"] == "high"


def test_a_blank_or_ditto_artist_is_carried_and_never_stated():
    found = by_number(entries(PAGE)[0])
    blank = found["362"]
    assert blank["artist_verbatim"] is None and blank["artist_carried"] == "Diego Velasquez"
    assert blank["artist_basis"] == "blank" and blank["parse_confidence"] == "medium"
    ditto = found["365"]
    assert ditto["artist_verbatim"] is None and ditto["artist_basis"] == "ditto"
    assert ditto["artist_carried"] == "Horace Vernet (attribué à)"
    assert ditto["reporter_verbatim"] == "Idem" and ditto["reporter_ditto"] is True


def test_a_qualifier_stays_with_the_artist_and_a_row_with_no_gap_is_read_by_a_title_word():
    entry = by_number(entries(PAGE)[0])["364"]
    assert entry["artist_verbatim"] == "Horace Vernet (attribué à)" and entry["artist_qualifier"].startswith("attribué")
    assert entry["title_verbatim"] == "Portrait de la nourrice"


def test_a_row_with_no_reporter_invents_none():
    entry = by_number(entries(PAGE)[0])["367"]
    assert entry.get("reporter_verbatim") is None and entry["parse_confidence"] == "low"


def test_a_page_read_by_columns_keeps_numbers_and_raw_text_and_fills_nothing_else():
    found = by_number(entries(COLUMNS)[0])
    entry = found["383"]
    assert entry["parse_note"] == "column_dump" and entry["parse_confidence"] == "low"
    assert entry["file_number"] == "33.674" and "Winterhalter" in entry["raw_text"]
    assert not any(entry.get(k) for k in ("artist_verbatim", "title_verbatim", "reporter_verbatim", "size_verbatim"))
    assert found["385"]["artist_verbatim"] == "Rik Wouters"


def test_a_size_or_year_at_the_head_of_a_line_is_no_row():
    text = ("\n\f[page 9]\n10 32.000 Corot \t Paysage avec un arbre, grand tableau peint en \n"
            "1850 pour un ami \t Mme Blanc \n50 X 42 cm \t M. Noir \n")
    assert list(by_number(entries(text)[0])) == ["10"]


def test_a_school_is_not_an_artist():
    text = "\n\f[page 9]\n10 32.000 Ec. française XVIIIe . \t Portrait de femme \t M. Noir \n11 32.001 » \t » Tête d'enfant \t Idem \n"
    found = by_number(entries(text)[0])
    assert found["10"]["school_verbatim"].startswith("Ec. française") and found["10"].get("artist_verbatim") is None
    assert found["11"].get("artist_carried") is None


def test_annotated_copies_are_marked_and_the_index_gives_no_entries():
    found, _ = entries(PAGE, "T_2_annot")
    assert found and all(e["repeat_of"] == "T_2" for e in found)
    assert entries(PAGE, "index_general_peintres")[0] == []
    assert sum(v.repeat_of is None and v.entries for v in rbs.VOLUMES) == 7 and len(rbs.VOLUMES) == 11


def test_a_book_row_has_no_artist():
    entry = entries("\n\f[page 9]\n10 32.025 Vie privée du Roi de Prusse. Amsterdam, 1784 \t  Mme Blanc \n", "T7_Archives_manuscrits_livres_rares")[0][0]
    assert entry["category"] == "book" and "artist_verbatim" not in entry
    assert entry["title_verbatim"].startswith("Vie privée")


FEED = b"""<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><ListRecords>
<record><header><identifier>nk_snk_1</identifier><datestamp>2026-11-06T00:00:00Z</datestamp><setSpec>snk</setSpec></header>
<metadata><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:nk="https://wo2.collectienederland.nl/nk/terms/" xmlns:nave="http://schemas.delving.eu/nave/terms/">
<nk:TimelineEntry rdf:about="u/2"><nk:timeline_owner xml:lang="en">Dealer B</nk:timeline_owner><nk:timeline_owner xml:lang="nl">Handelaar B</nk:timeline_owner>
<nk:timeline_sort_order>2</nk:timeline_sort_order><nk:timeline_type>herkomstreconstructie</nk:timeline_type><nk:timeline_source>Archief SNK nr.762</nk:timeline_source></nk:TimelineEntry>
<nk:TimelineEntry rdf:about="u/1"><nk:timeline_owner xml:lang="nl">Eigenaar A</nk:timeline_owner><nk:timeline_sort_order>1</nk:timeline_sort_order><nk:timeline_type>herkomstreconstructie</nk:timeline_type></nk:TimelineEntry>
<nk:TimelineEntry rdf:about="u/3"><nk:timeline_value xml:lang="nl">Zaak X</nk:timeline_value><nk:timeline_notes xml:lang="nl">A decision text.</nk:timeline_notes><nk:timeline_sort_order>951</nk:timeline_sort_order><nk:timeline_type>restitutionCase</nk:timeline_type><nk:timeline_link>https://x/advies_1.html</nk:timeline_link></nk:TimelineEntry>
<nk:CHO rdf:about="https://x/id/cho/other"><dc:title xml:lang="nl">Verkeerd</dc:title></nk:CHO>
<nk:CHO rdf:about="https://x/id/cho/1"><dc:title xml:lang="nl">In den storm</dc:title><nave:material xml:lang="nl">olieverf op doek</nave:material>
<nk:dimension><nk:Dimension rdf:about="b"><nk:heightLength>80 cm</nk:heightLength><nk:width>100 cm</nk:width></nk:Dimension></nk:dimension>
<nk:creator><nk:Creator rdf:about="c"><nk:creatorName xml:lang="nl">Zon, J.A.</nk:creatorName></nk:Creator></nk:creator>
<nk:creator><nk:Creator rdf:about="d"><nk:creatorName xml:lang="nl">Onbekend</nk:creatorName></nk:Creator></nk:creator></nk:CHO>
<nk:NKRecord rdf:about="https://x/id/snk/1"><nk:cho rdf:resource="https://x/id/cho/1"/><nk:collectionType>SNK</nk:collectionType><nk:currentRestitutionState>Geen verzoek</nk:currentRestitutionState></nk:NKRecord>
<nk:SNKDeclaration rdf:about="e"><nk:snkNumber>13424</nk:snkNumber><nk:snkStatus>confiscatie</nk:snkStatus><nk:snkSource>Archief SNK nr.750</nk:snkSource></nk:SNKDeclaration>
<nk:ResearchInformation rdf:about="r"><nk:researchConclusion>A research note that must not be kept.</nk:researchConclusion></nk:ResearchInformation>
</rdf:RDF></metadata></record>
<record><header status="deleted"><identifier>gone</identifier><setSpec>snk</setSpec></header></record>
</ListRecords></OAI-PMH>"""


def test_the_feed_keeps_its_citations_order_and_label_and_leaves_research_notes_out():
    counts = COUNTS()
    (record, steps), = dutch_portal.read_pages([gzip.compress(FEED), gzip.compress(FEED)], counts)
    assert record["record_id"] == "nk_snk_1" and record["title"] == "In den storm"
    assert record["creator_names"] == ["Zon, J.A."] and (record["height_cm"], record["width_cm"]) == ("80", "100")
    assert record["feed"] == dutch_portal.FEED and record["terms"] == dutch_portal.TERMS_LABEL
    assert record["declarations"][0]["source"] == "Archief SNK nr.750" and record["restitution_state"] == "Geen verzoek"
    assert [s["party_verbatim"] for s in steps[:2]] == ["Eigenaar A", "Handelaar B"]
    assert steps[1]["archive_source"] == "Archief SNK nr.762"
    assert steps[2]["step_type"] == "restitutionCase" and steps[2]["link"] == "https://x/advies_1.html"
    assert steps[2]["notes_verbatim"] is None and "decision text" not in json.dumps(steps).casefold()
    assert counts["portal_rows_repeated"] == 1 and counts["portal_rows_deleted_or_empty"] == 2
    assert counts["portal_research_notes_left_out"] == 2
    assert "research note" not in json.dumps([record, steps])


def listed(artist, title, size=None, **more):
    first, second = size or (None, None)
    return {"ref": "rbs:T_2:p1:1", "volume": "T_2", "pdf_page": 1, "number": "1", "category": "painting_or_drawing",
            "artist_verbatim": artist, "title_verbatim": title, "size_first_cm": first, "size_second_cm": second,
            "size_verbatim": f"{first} X {second}" if first else None, "reporter_verbatim": "M. Noir",
            "parse_confidence": "high", **more}


def subject(artist, title, size=None, french=True):
    return lm.Subject("notice", "MNR1", [artist], title, size, french)


def outcome(artist, title, entry, size=None, french=True):
    counts = COUNTS()
    result = lm.check(subject(artist, title, size, french), lm.Index([entry], counts))
    return "could_not_check" if result["why_not"] else "possible_match" if result["candidates"] else "no_match"


@pytest.mark.parametrize("name,keys", [
    ("VIGEE-LE BRUN Elisabeth Louise", {"vigeelebrun"}), ("Elisabeth Vigée - Lebrun (attribué à)", {"vigeelebrun"}),
    ("Hendrick van Avercamp", {"avercamp"}), ("LOO Carle van", {"loo"}), ("Goyen, Jan van", {"goyen"}),
    ("Rembrandt van Rijn", {"rembrandt"}), ("BRUEGHEL Jan II dit le Jeune", {"brueghel"})])
def test_a_family_name_is_read(name, keys):
    assert keys <= lm.read_name(name).keys


@pytest.mark.parametrize("name", ["Anonyme", "French School", "Maître de l'Adoration", "Ec. française", ""])
def test_no_named_artist(name):
    assert lm.read_name(name) is None
    assert outcome(name, "Portrait du roi Murat", listed("Horace Vernet", "Portrait du roi Murat")) == "could_not_check"


def test_a_record_with_no_title_words_cannot_be_checked():
    assert outcome("VERNET Horace", "Sans titre", listed("Horace Vernet", "Le roi")) == "could_not_check"
    assert outcome("VERNET Horace", "", listed("Horace Vernet", "Le roi")) == "could_not_check"


def test_artist_title_and_no_stated_size_are_a_possible_match():
    entry = listed("Jean-Baptiste Greuze", "La cruche cassée. Cadre doré")
    assert outcome("GREUZE Jean-Baptiste", "La Cruche cassée", entry) == "possible_match"


def test_another_forename_or_title_is_no_match():
    assert outcome("VERNET Carle", "Portrait du roi Murat", listed("Horace Vernet", "Portrait du roi Murat")) == "no_match"
    assert outcome("VERNET Horace", "Le Bombardement d'Alger", listed("Horace Vernet", "Portrait du roi Murat")) == "no_match"


def test_a_misread_letter_is_forgiven_only_in_a_long_name():
    assert outcome("FRAGONARD Honoré", "La Lettre d'amour", listed("Fragonaid", "La lettre d'amour")) == "possible_match"
    assert outcome("HALS Frans", "La Lettre d'amour", listed("Hols", "La lettre d'amour")) == "no_match"


def test_common_words_alone_never_match():
    entry = listed("Camille Corot", "Portrait de jeune femme", ("40", "30"))
    assert outcome("COROT Camille", "Jeune femme, portrait", entry) == "no_match"
    assert outcome("COROT Camille", "Jeune femme, portrait", entry, (40.0, 30.0)) == "no_match"


def test_an_uncommon_word_needs_cover_a_second_uncommon_word_or_a_close_size():
    entry = listed("Camille Corot", "Moissonneurs sur la route de Sèvres", ("40", "30"))
    assert outcome("COROT Camille", "Les Moissonneurs du soir", entry) == "no_match"
    assert outcome("COROT Camille", "Les Moissonneurs du soir", entry, (41.0, 31.0)) == "possible_match"
    assert outcome("COROT Camille", "Les Moissonneurs du soir", entry, (43.0, 33.0)) == "no_match"
    assert outcome("COROT Camille", "La route de Sèvres, vue prise au soir", entry) == "possible_match"


def test_a_one_word_title_needs_an_agreeing_size():
    entry = listed("Claude Monet", "Les Nymphas", ("90", "92"))
    assert outcome("MONET Claude", "Nymphéas", entry, (90.0, 92.0)) == "possible_match"
    assert outcome("MONET Claude", "Nymphéas", listed("Claude Monet", "Les Nymphas")) == "no_match"


def test_a_work_in_a_museum_before_the_war_is_not_compared():
    counts = COUNTS()
    entry = listed("Jean-Baptiste Greuze", "La cruche cassée")
    held = lm.Subject("museum", "joconde:1", ["GREUZE Jean-Baptiste"], "La Cruche cassée", None, True, None, 1911)
    result = lm.check(held, lm.Index([entry], counts))
    assert result["held_before_war"] is True and not result["candidates"] and result["why_not"] is None
    later = lm.Subject("museum", "joconde:2", ["GREUZE Jean-Baptiste"], "La Cruche cassée", None, True, None, 1950)
    assert lm.check(later, lm.Index([entry], counts))["candidates"]


def test_a_stated_size_that_does_not_fit_rules_it_out_in_either_order():
    entry = listed("Jean-Baptiste Greuze", "La cruche cassée", ("100", "80"))
    assert outcome("GREUZE Jean-Baptiste", "La Cruche cassée", entry, (80.0, 102.0)) == "possible_match"
    assert outcome("GREUZE Jean-Baptiste", "La Cruche cassée", entry, (40.0, 30.0)) == "no_match"


def test_a_title_outside_french_needs_the_size():
    entry = listed("Elisabeth Vigée-Lebrun", "Vierge et les bergers", ("60", "50"))
    assert outcome("Elisabeth Vigée Le Brun", "Madonna with Shepherds", entry, french=False) == "no_match"
    assert outcome("Elisabeth Vigée-Lebrun", "Madonna with Shepherds", entry, (61.0, 50.0), False) == "possible_match"


def test_only_paintings_outside_the_repeats_are_read():
    assert outcome("GREUZE Jean", "La Cruche cassée", listed("Jean Greuze", "La cruche cassée", repeat_of="T_2")) == "no_match"
    assert outcome("GREUZE Jean", "La Cruche cassée", listed("Jean Greuze", "La cruche cassée", category="book")) == "no_match"


def test_a_carried_artist_can_be_matched_and_says_so():
    entry = listed(None, "La cruche cassée", artist_carried="Jean Greuze", artist_basis="ditto")
    counts = COUNTS()
    result = lm.check(subject("GREUZE Jean", "La Cruche cassée"), lm.Index([entry], counts))
    payload = lm.check_payload(result)
    candidate = next(p for k, n, p in payload if n == "loss_candidate")
    assert candidate["artist_listed"] == "Jean Greuze" and candidate["artist_basis_entry"] == "ditto"
    assert candidate["claim_label"] == rbs.CLAIM_LABEL and candidate["volume"] == "T_2" and candidate["pdf_page"] == "1"
    assert "score" not in json.dumps(payload)


def test_a_notice_title_that_is_only_its_ref_is_no_title():
    version = rec._version("notice:MNR9", "pop:MNR9", "2026-11-06T00:00:00Z", "MNR9", "french_notice", [("notice", "french_notice", {
        "ref": "MNR9", "collection": "mnr", "title": "MNR9", "artist_verbatim": "GREUZE Jean"})])
    subject, = lm.subjects_of([version])
    assert subject.title is None
    assert lm.check(subject, lm.Index([], COUNTS()))["why_not"] == "no title words"


def test_notice_sizes_are_read_with_their_unit():
    assert lm.notice_size("H. 0,54 ; La. 0,40 m.") == (54.0, 40.0)
    assert lm.notice_size("H. 20 ; La. 30 cm") == (20.0, 30.0)
    assert lm.notice_size("Panneau central : H. 1,03 ; La. 0,70 m. ; volets : H. 1,05 ; La. 0,29 m.") is None
    assert lm.notice_size("H. 20 ; La. 30") is None


def test_the_plugin_gives_three_outcomes_and_keeps_the_entry_citation():
    assert loss_list_match(subject={"a_can_check": False}, groups={"candidates": []}, settings={}) is None
    none = loss_list_match(subject={"a_can_check": True}, groups={"candidates": []}, settings={})
    assert none["outputs"]["loss"] == "no_match"
    candidate = {"id": "c", "a_candidate_no": "0", "a_artist_listed": "Greuze", "a_title_listed": "La cruche", "a_reporter_listed": "M. Noir",
                 "a_volume": "T_2", "a_pdf_page": "9", "a_number": "12"}
    found = loss_list_match(subject={"a_can_check": True}, groups={"candidates": [candidate]}, settings={})
    assert found["outputs"]["loss"] == "possible_match" and found["depends_on"] == ["c"]
    assert "T_2" in found["outputs"]["detail"] and "PDF page 9" in found["outputs"]["detail"]
    assert "carried" not in found["outputs"]["detail"]
    carried = loss_list_match(subject={"a_can_check": True}, groups={"candidates": [{**candidate, "a_artist_basis_entry": "ditto"}]}, settings={})
    assert "carried from the row above" in carried["outputs"]["detail"]
    held = loss_list_match(subject={"a_can_check": True, "a_held_before_war": True}, groups={"candidates": []}, settings={})
    assert held["outputs"] == {"loss": "no_match", "detail": "in a museum before 1939, so not compared"}


def test_the_sources_reach_the_check_as_items(tmp_path):
    root, labels, units = world(tmp_path)
    text = root / "records" / "rbs" / "text" / "T_2.txt"
    text.write_text("\n\f[page 9]\n10 32.000 Claude Monet \t La marine de Pourville \t M. Noir \n", encoding="utf-8")
    feed = root / "records" / "nk_wo2" / "oai_edm" / "page00000.xml.gz"
    feed.write_bytes(gzip.compress(FEED))
    museum = root / "laptop" / "sources-mosaic" / "out" / "records" / "museum_aic.jsonl"
    museum.write_text(json.dumps({"subtype": "museum_object", "attrs": {
        "object_id": "9", "institution": "AIC", "title": "Marine of Pourville", "end_year": 1882,
        "artist_names": ["Claude Monet"], "height_cm": 60.0, "width_cm": 73.0}}) + "\n", encoding="utf-8")
    reading = rec.read_all(root, labels, units)
    assert reading.counts["loss_entry"] == 1 and reading.counts["portal_record"] == 1 and reading.counts["portal_step"] == 3
    assert any(key.endswith("T_2.txt") for key in reading.hashes) and any(key.endswith("page00000.xml.gz") for key in reading.hashes)
    pack = parse_pack(yaml.safe_load((_paths.ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8")))
    found = extract(pack, reading.versions, {})
    kinds = collections.Counter(item.term for item in found.items)
    assert kinds["loss_entry"] == 1 and kinds["portal_record"] == 1 and kinds["portal_step"] == 3
    assert kinds["loss_match_record"] >= 3
    entry = next(v for v in reading.versions if v.doc_kind == "loss_entry").values[0].payload
    for key in ("volume", "pdf_page", "raw_text", "source_page", "source_file", "licence", "claim_label"):
        assert entry[key]
