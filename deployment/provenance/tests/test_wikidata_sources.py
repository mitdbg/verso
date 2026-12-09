"""The Wikidata painting lists, the Commons licence files, Goupil's stock books and the ERR cards and
albums, read by their own source: every row counted, words kept as written, ids unique, facts the same
when streamed, and the records snapshot unchanged byte for byte."""
import collections
import hashlib
import json

import pytest
import yaml

from tests import _paths
from tests.test_records import world, write

from provenance_packs import extract, parse_pack  # noqa: E402
from okg.substrate.library.sources.document_versions import DocumentVersionFacts  # noqa: E402
from provenance_sources import err_records as E, owner_index, records as rec, wikidata_source as S, wikidata_sources as W  # noqa: E402

FP = "http://commons.wikimedia.org/wiki/Special:FilePath/"
WD = "http://www.wikidata.org/entity/"
ARTIST = '<bdi><a href="https://en.wikipedia.org/wiki/en:X" title="w:en:X"><span title="Dutch painter (1675-1745)">Willem van der Hagen</span></a></bdi>'
CARD = """<div id="content"><table>
<tr><th class="view">Owner:</th><td><a href='owner_view.php?Owner__ownerid=42'>Alphonse Kann &#151; St-Germain-en-Laye, France</a></td></tr>
<tr><th class="view">Inventory No.:</th><td>Ka 1<br />1-1202</td></tr>
<tr><th class="view">Artist:</th><td>Courbet</td></tr>
<tr><th class="view">Title:</th><td>Frau mit Ziege</td></tr>
<tr><th class="view">Literature:</th><td></td></tr>
                    <tr>
                        <th class="view">Munich No.:</th>
                        <td>403/2</td>
                    </tr>
<tr><th class="view">Transfer place:</th><td>Lager Peter</td></tr>
<tr><th class="view">Transfer date:</th><td>1941-02-01</td></tr>
<tr><th class="view">Repatriated to France?</th><td>Yes</td></tr>
<tr><th class="view">Repatriation date:</th><td>1946-05-23</td></tr>
<tr><th class="view">Artist:</th><td>Gustave Courbet</td></tr>
<tr><th class="view">Odd label:</th><td>kept</td></tr>
</table></div>"""

DATA = {
    "wikidata/wikidata_filter.jsonl": [
        {"id": "wikidata:Q10", "file": "A_capriccio.jpg", "url": "https://thumb/a.jpg", "out": "wikidata/1/Q10.jpg", "max_px": 512},
        {"id": "wikidata:Q11", "file": "B.png", "url": "https://thumb/b.png", "out": "wikidata/1/Q11.png", "max_px": 512}],
    "records/wd_filter_licences.jsonl": [
        {"file": "A_capriccio.jpg", "w": 472, "h": 392, "licence": {"Artist": ARTIST, "Credit": "Willem van der Hagen", "LicenseShortName": "Public domain", "Copyrighted": "False"}},
        {"file": "Elsewhere.jpg", "w": 1, "h": 1, "licence": {}}],
    "records/wd_meta.jsonl.gz": [
        {"q": "Q10", "f": "inception", "v": "1700"}, {"q": "Q10", "f": "creator_country", "v": "Q29999"},
        {"q": "Q10", "f": "creator_country", "v": "Q55"}, {"q": "Q99", "f": "inception", "v": "1500"}],
    "records/wd_paintings_p18.jsonl.gz": [{"q": "Q10", "image": FP + "A%20capriccio.jpg"}, {"q": "Q12", "image": FP + "C.jpg"}],
    "records/wd_paintings_p18_retry.jsonl.gz": [{"q": "Q11", "image": FP + "B.png"}],
    "records/wd_restricted_ids.jsonl.gz": [
        {"kind": "err", "q": "Q10", "id": "102", "image": FP + "a.jpg"}, {"kind": "err", "q": "Q10", "id": "102", "image": FP + "b.jpg"},
        {"kind": "lostart", "q": "Q20", "id": "542126", "image": None}],
    "records/commons_linz_licences.jsonl": [
        {"file": "A B.jpg", "category": "Category:Linz", "w": 5, "h": 6, "licence": {"LicenseShortName": "CC BY-SA 4.0", "LicenseUrl": "https://cc/by-sa/4.0"}}],
    "records/err_albums_mmf.jsonl": [
        {"naId": 7373110, "title": "Franz. um 1800: \"Tischkonsole\"", "useRestriction": {"status": "Unrestricted"}, "digitalObjects": [{"objectFilename": "HD1.jpg"}]},
        {"naId": 7373110, "title": "Franz. um 1800: \"Tischkonsole\"", "useRestriction": {"status": "Unrestricted"}, "digitalObjects": [{"objectFilename": "HD1.jpg"}]},
        {"naId": 7373110, "title": "a second reading", "digitalObjects": []}],
    "records/err_albums_rg_238.jsonl": [{"record": {"naId": 118734176, "title": "Im Kampf", "accessRestriction": {"status": "Unrestricted"}}}],
}
GOUPIL = [
    {"subtype": "stock_book_entry", "key": "G-1~30cf3dd6", "attrs": {
        "pi_record_no": "G-1", "dealer": "Goupil & Cie", "title": "Vue de ville", "title_display": "Goupil 1: J. Weissenbruck, Vue de ville",
        "artist_names": ["J. Weissenbruck"], "artist_identity_keys": ["ulan:1"], "buyer_names": ["Mr Van Dam à Rotterdam"],
        "normalised_by": ["sale_date:date-ymd-1"], "sale_earliest_start": "1863-05-04", "sale_date_year": "1863",
        "page_image_url": "http://hdl.handle.net/10020/900239_FL1647151", "transaction": "Vendu"}},
    {"subtype": "stock_book_entry", "key": "G-2", "attrs": {"pi_record_no": "G-2", "title_display": "Goupil 2"}},
    {"subtype": "person", "key": "p1", "attrs": {}}, {"subtype": "provenance_event", "key": "e1", "attrs": {}},
    {"subtype": "provenance_event", "key": "e2", "attrs": {}}]
WIKIDATA_ROWS = [  # Q1 and Q3 state a Munich number, as in tests/test_records.world; Q5 and Q6 do not
    {"item": WD + "Q1", "label": "Landschaft", "munich": "100/2"},
    {"item": WD + "Q5", "label": "Margarete Eisenmann", "type": WD + "Q5", "lostart": "601296", "proveana": "act10004422"},
    {"item": WD + "Q5", "label": "Margarete Eisenmann", "type": WD + "Q5", "lostart": "601296", "proveana": "act10004422"},
    {"item": WD + "Q6", "label": "Landschaft mit Tobias", "inventory": "2007.223.32", "image": FP + "T.jpg"},
    {"item": WD + "Q6", "label": "Landscape with Tobias", "inventory": "2007.223.32", "image": FP + "T.jpg"}]


def shared(root):
    """The files this source shares with the records source, as tests/test_records.world writes some of them."""
    write(root / rec.WIKIDATA_ROWS, [
        {"item": WD + "Q1", "label": "Landschaft", "munich": "100/2"}, {"item": WD + "Q1", "label": "Landscape", "munich": "100/2"},
        {"item": WD + "Q2", "label": "no number"}, {"item": WD + "Q3", "label": "Marine", "munich": "4337", "mnr": "MNR00001"},
        {"item": WD + "Q4", "label": "Sans numero", "mnr": "MNR00002"}, *WIKIDATA_ROWS[1:]])
    write(root / "records" / "commons_licences.jsonl", [{"file": "A B.jpg", "licence": {"LicenseShortName": "PD"}}])
    write(root / "manifests" / "commons.jsonl", [{"id": "commons:A B.jpg", "url": "u", "out": "commons/A_B.jpg"}])
    write(root / W.GOUPIL, GOUPIL)
    (root / "images" / "commons").mkdir(parents=True, exist_ok=True)
    (root / "images" / "commons" / "A_B.jpg").write_bytes(b"x")


def own(root):
    """The files only this source reads, and saved ERR pages."""
    for name, rows in DATA.items():
        write(root / name, rows)
    write(root / "manifests" / "commons_linz.jsonl", [])
    pages = root / E.PAGES
    pages.mkdir(parents=True)
    index = []
    for card, page in (("102", CARD), ("103", "<html>other</html>"), ("104", CARD), ("105", CARD)):
        data = page.encode("utf-8")
        if card != "105":
            (pages / f"{card}.html").write_bytes(data)
        index.append({"card_id": card, "url": f"https://www.errproject.org/jeudepaume/card_view.php?CardId={card}",
                      "fetched_at": "2026-11-06T20:00:31+00:00", "status": 200, "sha256": hashlib.sha256(data).hexdigest()})
    index[2]["sha256"] = "0" * 64  # 104 changed since it was listed
    index += [{"card_id": "106", "status": 502}, {"card_id": "107", "status": 200, "valid": False, "sha256": "x"}]
    body = "".join(json.dumps(r) + "\n" for r in index) + '{"card_id": "108", "sta'  # the fetch is writing this line
    (root / E.INDEX).write_text(body, encoding="utf-8")


def held(tmp_path):
    root = tmp_path / "data"
    shared(root)
    own(root)
    return root


def read(root):
    counts = collections.Counter()
    hashes = {key: S.file_hash(path) for key, path in S.files(root)}
    return list(S.versions(root, hashes, counts)), counts


def kinds(versions):
    return collections.Counter(v.doc_kind for v in versions)


def test_every_row_is_counted_and_each_source_adds_up(tmp_path):
    versions, c = read(held(tmp_path))
    assert kinds(versions) == {"wd_painting_list_entry": 3, "wd_filter_image": 2, "wd_registry_id": 2, "wd_item_fields": 4,
                               "commons_file_licence": 2, "goupil_stock_entry": 2, "err_card": 2, "nara_err_album": 3,
                               "wikidata_read_summary": 1}
    assert c["wd_list_rows_read"] == c["wd_painting_list_entry"] == 3
    assert c["wd_meta_rows_read"] == c["wd_meta_rows_used"] + c["wd_meta_rows_left_out_item_not_in_list"] == 4
    assert (c["wd_meta_items_not_in_list"], c["wd_painting_list_entry_with_meta"]) == (1, 1)
    assert c["wd_filter_rows_read"] == c["wd_filter_image"] == 2 and c["wd_filter_items_without_licence_row"] == 1
    assert c["wd_filter_licence_rows_read"] == c["wd_filter_licence_rows_used"] + c["wd_filter_licence_rows_left_out_no_item"] == 2
    assert c["wd_registry_rows_read"] == c["wd_registry_rows_used"] + c["wd_registry_rows_merged_same_id"] == 3
    assert c["wd_rows_read"] == c["wd_rows_used"] + c["wd_rows_left_out_munich_item_read_as_stated_number"] == 9
    assert c["wd_rows_left_out_munich_item_read_as_stated_number"] == 3
    assert c["commons_licences_rows_read"] == c["commons_licences_used"] == 1 and c["commons_linz_licences_used"] == 1
    assert c["goupil_file_rows_read"] == c["goupil_stock_entry"] + sum(v for k, v in c.items() if k.startswith("goupil_rows_left_out_")) == 5
    assert (c["goupil_rows_left_out_person"], c["goupil_rows_left_out_provenance_event"]) == (1, 2)
    assert c["err_index_rows_read"] == c["err_card"] + sum(v for k, v in c.items() if k.startswith("err_index_rows_left_out_")) == 7
    assert {k: v for k, v in c.items() if k.startswith("err_index_rows_left_out_")} == {
        "err_index_rows_left_out_status_502": 1, "err_index_rows_left_out_failed_fetch_check": 1,
        "err_index_rows_left_out_page_not_on_disk": 1, "err_index_rows_left_out_page_differs_from_index": 1,
        "err_index_rows_left_out_last_line_incomplete": 1}
    assert c["err_album_rows_read"] == c["nara_err_album"] + c["err_album_rows_left_out_same_record_again"] == 4
    assert c["err_album_rows_kept_same_id_differs"] == 1
    summary = versions[-1]
    assert summary.entity == S.SUMMARY_ENTITY and summary.values[0].name == "wikidata_read_counts"
    assert summary.values[0].payload["err_card"] == 2 and summary.values[0].payload["wd_painting_list_entry"] == 3


def test_ids_are_unique_and_prefixed_by_source(tmp_path):
    versions, _ = read(held(tmp_path))
    assert len({(v.entity, v.family) for v in versions}) == len(versions) == len({(v.entity, v.version) for v in versions})
    assert all(v.entity.startswith(S.ENTITY_PREFIXES) for v in versions)
    assert all(value.name == v.doc_kind for v in versions[:-1] for value in v.values)
    assert {v.entity for v in versions if v.doc_kind == "err_card"} == {"err-card:102", "err-card:103"}
    albums = sorted(v.family for v in versions if v.doc_kind == "nara_err_album")
    assert albums[0] == "err_albums_mmf:7373110" and albums[1].startswith("err_albums_mmf:7373110:") and albums[2] == "err_albums_rg_238:118734176"


def test_words_are_kept_as_written(tmp_path):
    versions, _ = read(held(tmp_path))
    by = {(v.entity, v.family): v.values[0].payload for v in versions}
    listed = by[("wikidata-item:Q10", "wd-painting-list")]
    assert listed["image"] == FP + "A%20capriccio.jpg" and listed["inception"] == ["1700"] and listed["creator_country"] == ["Q29999", "Q55"]
    assert listed["list_file"] == "records/wd_paintings_p18.jsonl.gz" and listed["url"] == "https://www.wikidata.org/wiki/Q10"
    image = by[("wikidata-item:Q10", "wd-filter-image")]
    assert image["artist_html"] == ARTIST and image["artist_words"] == "Willem van der Hagen" and image["licence_short_name"] == "Public domain"
    assert image["image_on_disk"] is False and "image_path" not in image and image["terms"] == W.COMMONS_TERMS
    assert "licence_short_name" not in by[("wikidata-item:Q11", "wd-filter-image")]
    assert by[("wikidata-item:Q10", "wd-registry:err:102")]["images"] == [FP + "a.jpg", FP + "b.jpg"]
    person = by[("wikidata-item:Q5", "wd-item-fields")]
    assert (person["rows"], person["label_values"], person["lostart_values"]) == (2, ["Margarete Eisenmann"], ["601296"])
    assert by[("wikidata-item:Q6", "wd-item-fields")]["label_values"] == ["Landschaft mit Tobias", "Landscape with Tobias"]
    assert ("wikidata-item:Q1", "wd-item-fields") not in by
    commons = by[("commons-file:A B.jpg", "commons-licences")]
    assert commons["image_path"] == "commons/A_B.jpg" and commons["licence_short_name"] == "PD"
    assert by[("commons-file:A B.jpg", "commons-linz-licences")]["licence_url"] == "https://cc/by-sa/4.0"
    entry = by[("goupil:G-1~30cf3dd6", "goupil-stock-book")]
    assert entry["buyer_names"] == ["Mr Van Dam à Rotterdam"] and entry["url"] == "http://hdl.handle.net/10020/900239_FL1647151"
    assert not {"normalised_by", "artist_identity_keys", "sale_earliest_start"} & set(entry) and entry["sale_date_year"] == "1863"
    card = by[("err-card:102", "err-card-page")]
    assert card["owners"] == ["Alphonse Kann — St-Germain-en-Laye, France"] and card["owner_ids"] == ["42"]
    assert (card["inventory_number"], card["munich_no"], card["artist"]) == ("Ka 1\n1-1202", "403/2", "Courbet")
    assert card["transfers"] == [{"place": "Lager Peter", "date": "1941-02-01"}]
    assert card["repatriations"] == [{"to": "France", "value": "Yes", "date": "1946-05-23"}]
    assert card["other_fields"] == [["Artist", "Gustave Courbet"], ["Odd label", "kept"]] and "literature" not in card
    assert card["disclaimer"] == E.ERR_DISCLAIMER and "robots.txt is 404" in card["terms"]
    assert card["fetched_at"] == "2026-11-06T20:00:31+00:00"
    assert next(v for v in versions if v.entity == "err-card:102").issued_at == "2026-11-06T20:00:31Z"
    album = by[("nara-err-album:7373110", "err_albums_mmf:7373110")]
    assert json.loads(album["record_verbatim"])["title"] == 'Franz. um 1800: "Tischkonsole"' and album["digital_objects"] == 1
    assert album["url"] == "https://catalog.archives.gov/id/7373110" and album["use_restriction"] == "Unrestricted"


def test_streamed_facts_equal_one_helper_holding_every_version(tmp_path):
    versions, _ = read(held(tmp_path))
    helper = DocumentVersionFacts("provenance")
    for v in versions:
        helper.add(v)
    streamed = list(S.facts("provenance", iter(versions)))
    whole = list(helper.facts())
    assert len(streamed) == len(whole) and sorted(map(repr, streamed)) == sorted(map(repr, whole))


def test_the_source_runs_from_the_registry_and_reports_its_token(tmp_path):
    registry = yaml.safe_load((_paths.ROOT / "source_registry.yaml").read_text(encoding="utf-8"))["sources"]["wikidata"]
    assert (registry["module"], registry["class"], registry["ownership_id"]) == (
        "provenance_sources.wikidata_source", "ProvenanceWikidata", "provenance.wikidata")
    assert registry["deletion_semantics"] == "missing_from_completed_scope" and "predecessor_source" not in registry
    source = S.ProvenanceWikidata(deployment="provenance", data_root=held(tmp_path))
    run = source.run("r", mode="scope_complete")
    assert run.completed_scope and run.applied_token_authority == "exact" and run.applied_raw_token and run.record_set is None
    assert sum(1 for _ in run.facts) > 0 and source.counts["err_card"] == 2


def test_a_file_that_changes_while_it_is_read_stops_the_run(tmp_path):
    root = held(tmp_path)
    hashes = {key: S.file_hash(path) for key, path in S.files(root)}
    write(root / W.WD_RESTRICTED, [])
    with pytest.raises(W.WikidataSourcesError, match="changed while it was read"):
        list(S.versions(root, hashes, collections.Counter()))


def test_the_records_snapshot_is_unchanged_byte_for_byte(tmp_path):
    root, labels, units = world(tmp_path)
    rec.save_snapshot(rec.read_all(root, labels, units), tmp_path / "before.json.gz")
    own(root)
    rec.save_snapshot(rec.read_all(root, labels, units), tmp_path / "after.json.gz")
    assert (tmp_path / "before.json.gz").read_bytes() == (tmp_path / "after.json.gz").read_bytes()


def test_no_new_value_name_is_read_by_a_check_or_the_pack(tmp_path):
    versions, _ = read(held(tmp_path))
    names = {value.name for v in versions for value in v.values}
    pack = parse_pack(yaml.safe_load((_paths.ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8")))
    # ERR cards are promoted to typed pack items; all other wikidata_source values stay unextracted.
    assert (names & {t.name for t in pack.terms}) == {"err_card"}
    assert not names & {"museum_painting", "french_notice", "stated_number", "property_card", "ledger_entry", "ownership_event", "read_counts"}
    extracted = extract(pack, versions, {}).items
    assert {item.term for item in extracted} == {"err_card"}
    assert not list(owner_index.owner_versions(versions, lambda key: [], collections.Counter()))


def test_build_err_network_extracts_collection_intake_transfer_and_ccp_edges():
    cards = [
        {
            "card_id": "101",
            "owners": ["Rothschild, Maurice de"],
            "collections": ["Rothschild"],
            "intake_place": "Jeu de Paume",
            "transfers": [{"place": "Neuschwanstein", "date": "1941-05-01"}, {"place": "Alt Aussee", "date": "1944-08-01"}],
            "munich_no": "4833",
            "repatriations": [{"to": "France", "value": "Yes", "date": "1946-10-30"}],
        },
        {
            "card_id": "102",
            "collections": ["Rothschild"],
            "intake_place": "Jeu de Paume",
            "transfers": [{"place": "Neuschwanstein", "date": "1941-05-02"}],
        },
    ]
    net = E.build_err_network(cards)
    assert net["summary"]["cards"] == 2
    edges = {(e["source"], e["target"], e["relation"]): e["weight"] for e in net["edges"]}
    assert edges[("collection:rothschild", "intake:jeu de paume", "intake")] == 2
    assert edges[("intake:jeu de paume", "transfer:neuschwanstein", "transferred_to")] == 2
    assert edges[("transfer:alt aussee", "depot:munich central collecting point", "recorded_at_ccp")] == 1
    assert edges[("depot:munich central collecting point", "repatriation:france", "repatriated_to")] == 1


def test_a_listed_item_twice_or_an_unknown_field_stops_the_read():
    with pytest.raises(W.WikidataSourcesError, match="listed twice"):
        list(W.painting_list([("a", [{"q": "Q1"}]), ("b", [{"q": "Q1"}])], {}, collections.Counter()))
    with pytest.raises(W.WikidataSourcesError, match="does not know"):
        W.wikidata_meta([{"q": "Q1", "f": "label", "v": "x"}], collections.Counter())
    with pytest.raises(W.WikidataSourcesError, match="Munich number and rows that do not"):
        list(W.items_without_number([{"item": "Q1", "munich": "1"}, {"item": "Q1"}], collections.Counter()))
    with pytest.raises(W.WikidataSourcesError, match="appears twice"):
        list(W.goupil_entries([{"subtype": "stock_book_entry", "key": "G-1"}] * 2, collections.Counter()))
    with pytest.raises(E.ErrError, match="broken line"):
        E.index_rows(b'{"card_id": "1"\n{"card_id": "2", "status": 200}\n', collections.Counter())
    with pytest.raises(E.ErrError, match="not a number"):
        E.index_rows(b'{"card_id": "../x", "status": 200}\n', collections.Counter())


def test_the_records_source_reads_none_of_this_sources_own_files(tmp_path):
    """The records source reads every file in manifests/, so this source keeps its image list elsewhere."""
    root, labels, units = world(tmp_path)
    own(root)
    records_keys = {key for key, _ in rec.Sources(root, labels, units).files()}
    own_keys = {key for key, _ in S.files(root)} - {key for key, _ in S.files(root) if key in ("manifests/commons.jsonl", "manifests/commons_linz.jsonl")}
    assert W.WD_FILTER in own_keys
    assert not (records_keys & {W.WD_FILTER})
    assert not any(key.startswith("manifests/") and key.endswith("wikidata_filter.jsonl") for key in records_keys)
