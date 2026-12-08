"""Held text sources: every file and row counted, ids unique, text kept, and nothing existing changed.

The fixtures copy each source's real layout and markup with made-up text: the rulings' terms do not
allow their words in a repository.
"""
import collections
import gzip
import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
import yaml

from tests import _paths
from tests.test_records import world

from okg.substrate.concord.packs import extract, parse_pack  # noqa: E402
from provenance_sources import adapters, document_sources as D, loss_match, owner_index, ownership, records as rec  # noqa: E402

PREFIXES = ("uk_sap:", "nl_rc:", "at_beirat:", "de_bk:", "aliu:", "buehrle:", "ru_lostart:", "na_snk:", "nepip:",
            "openartdata:", "getty-sale:")


def note(root: Path, folder: str, licence: str = "Open Government Licence v3.0 (test)") -> None:
    path = root / "records" / folder / "NOTE.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {folder}\nURL: https://example.org/{folder}\nDate read and fetched: 2026-11-06\n"
                    f"Licence wording: {licence}\nEvidence level and care: test care\n", encoding="utf-8")


def report(root: Path, folder: str, stem: str, text: str, pdf: bytes, log: list, url: str, pdf_name: str = None,
           pdf_folder: str = "pdf") -> None:
    (root / "records" / folder / "text").mkdir(parents=True, exist_ok=True)
    (root / "records" / folder / pdf_folder).mkdir(parents=True, exist_ok=True)
    if text is not None:
        (root / "records" / folder / "text" / f"{stem}.txt").write_text(text, encoding="utf-8")
    (root / "records" / folder / pdf_folder / (pdf_name or f"{stem}.pdf")).write_bytes(pdf)
    log.append({"url": url, "status": 200, "final": url, "sha256": hashlib.sha256(pdf).hexdigest()})


def nl_page(url: str, other: str, other_lang: str, body: str) -> bytes:
    return gzip.compress(f"""<html><head><link rel="canonical" href="{url}" />
<meta name="description" content="Samenvatting" /><meta property="og:title" content="Advies X - Restitutiecommissie" />
<meta property="article:modified_time" content="2025-06-10T10:10:14+00:00" /></head><body>
<ul><li id="menu-item-wpml-ls-38-{other_lang}" class="menu-item wpml-ls-item wpml-ls-item-{other_lang} wpml-ls-menu-item"><a href="{other}" title="switch">X</a></li></ul>
<main><h1>Advies X</h1><p>{body}</p><script>var x = 1;</script></main></body></html>""".encode("utf-8"))


def ru_page(heading: str, objects: list, stated: str) -> bytes:
    rows = "".join(f"""<tr>
		<td valign="top" align="center" width="30">{i}</td>
		<td class="clr"><pre></pre>
			<a href="/bitrix/urlrewrite.php{oid}/" title="card" class="highslide-item"><b>{title}</b></a><br>
			<b>Контрольный номер: </b><span>{i * 10}</span><br /><b>Заглавие / Наименование: </b><span>{title}</span><br /><b>Инвентарный (учетный) номер: </b><span>Ж-{i}</span><br />
		</td>
	</tr>""" for i, (oid, title) in enumerate(objects, start=1))
    return gzip.compress(f"""<html><head><title>Культурные ценности – Жертвы войны - razdel</title></head><body>
<h1>{heading}</h1><div class="news-detail"><h3>Раздел</h3>Текст раздела.<div style="clear:both"></div></div>
<font class="text">Утраченные предметы {stated}</font>
<table class="list" cellpadding="5"><TBODY>{rows}</TBODY></table></body></html>""".encode("utf-8"))


EAD = """<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE ead PUBLIC "x" "ead.dtd">
<ead><eadheader><eadid>2.08.42</eadid></eadheader><archdesc level="fonds"><did><unittitle>Archief SNK</unittitle></did>
<descgrp><p>Inleiding van de inventaris.</p></descgrp>
<dsc><c level="series"><did><unitid type="series_code">I</unitid><unittitle>EERSTE REEKS</unittitle></did>
<c level="file"><did><unitid identifier="1">1</unitid><unitid audience="internal" type="handle">http://hdl.handle.net/10648/a</unitid>
<unittitle>Stukken betreffende de commissie,</unittitle><unitdate normal="1944/1945">1944-1945</unitdate></did><scopecontent><p>Zie de inleiding</p></scopecontent></c>
<c otherlevel="filegrp" level="otherlevel"><did><unitid>---</unitid><unittitle>Groep een</unittitle></did></c>
<c otherlevel="filegrp" level="otherlevel"><did><unitid>---</unitid><unittitle>Groep twee</unittitle></did></c>
<c level="file"><did><unittitle>Zonder nummer</unittitle></did></c>
</c></dsc></archdesc></ead>"""


def xlsx(rows: list) -> bytes:
    """A workbook in the NEPIP file's form: shared strings and one sheet."""
    strings: list = []
    cells = []
    for r, row in enumerate(rows, start=1):
        out = []
        for c, value in enumerate(row):
            if value is None:
                continue
            ref = f"{chr(65 + c)}{r}"
            if isinstance(value, float):
                out.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                strings.append(value)
                out.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
        cells.append(f'<row r="{r}">{"".join(out)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as book:
        book.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        book.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(cells)}</sheetData></worksheet>')
    return buffer.getvalue()


NEPIP_ROWS = [list(D.NEPIP_COLUMNS),
              ["Ackland Art Museum", "2001.13.1", "Potter", "Italy", "Italy", "Jug", "decorative", "ceramics; Etruria", None, "A", 39366.6],
              ["Ackland Art Museum", "2001.13.1", "Potter", "Italy", "Italy", "Jug again", "decorative", "the same number", None, "A", 39366.6],
              ["Bureau of Jewish Education", "2016-014", "Anonymous", "Unknown", "Germany", "Wimpel", "judaica", "Linen", "https://example.org/w", "A", 42502.4]]

OAD = """<html><body><div class='post-body entry-content' id='post-body-1' itemprop='articleBody'>
<h2>(from Lootedart.com)</h2><div>THE RED FLAG NAMES ARE SET OUT BELOW</div>
<div><b>ALIU LIST OF RED FLAG NAMES</b></div><div>GERMANY</div>
<div class="MsoPlainText">Abb, Dr Gustav. Director of a library.</div>
<div class="MsoPlainText">Becker, Josef Robert. Cologne, Amhof 37.<br />Dealer, reported to have received objects from occupied countries.</div>
<div class="MsoPlainText">Abb, Dr Gustav. Repeated on the page.</div>
<div>FRANCE</div><div class="MsoPlainText">Dequoy, Roger. Paris dealer.</div>
<div>Source</div><div>NARA, accessed 2008</div>
</div><div class='post-footer'></div></body></html>"""

DESCRIPTION_HEADER = ["\ufeffcatalog_number", "sale_code", "sale_begin_year", "auc_house_name_1", "city_of_sale", "notes",
                      "portal_url_1", "portal_url_2"]
COPY_HEADER = ["\ufeffcatalog_number", "owner_code", "copy_number", "gri_has_copy", "price_recorded", "annotation_info", "", ""]


def csv_text(rows: list) -> str:
    out = io.StringIO()
    import csv
    csv.writer(out, lineterminator="\r\n").writerows(rows)
    return out.getvalue()


def documents_world(root: Path) -> Path:
    """Every held text source, in the folder layout the fetch wrote."""
    logs = root / "logs" / "b3"
    logs.mkdir(parents=True, exist_ok=True)
    found: dict = collections.defaultdict(list)
    for folder in ("uk_sap", "nl_rc", "at_beirat", "de_bk", "aliu", "buehrle", "ru_lostart", "na_snk", "nepip", "openartdata"):
        note(root, folder)
    report(root, "uk_sap", "5a74f57140f0_0063", "[page 1]\nREPORT OF THE PANEL\n[page 2]\nThe painting, NK 1234, inv. no. 1985.3.\x00\n",
           b"pdf one", found["sap"], "https://assets.publishing.service.gov.uk/media/5a74f57140f0b6/0063.pdf")
    report(root, "uk_sap", "5a7e149ced91_Report_of_the_Panel_in_respect_of", None, b"pdf two", found["sap"],
           "https://assets.publishing.service.gov.uk/media/5a7e149ced91/Report.pdf", pdf_name="5a7e149ced91_Report_of_the_Panel_in_respect_of")
    report(root, "at_beirat", "Bauer_Otto_2004-06-22", "[page 1]\nBESCHLUSS\nInv.Nr. 1939/0048 und Munich number 46491.\n",
           b"at de", found["at_besch"], "https://provenienzforschung.gv.at/beiratsbeschluesse/Bauer_Otto_2004-06-22.pdf")
    report(root, "at_beirat", "Bauer_Otto_2004-06-22_englisch", "[page 1]\nDECISION\nInv. no. 1939/0048.\n",
           b"at en", found["at_besch"], "https://provenienzforschung.gv.at/beiratsbeschluesse/Bauer_Otto_2004-06-22_englisch.pdf")
    report(root, "de_bk", "04_0QS2QbApdrJvRzbv", "[page 1]\nEmpfehlung der Beratenden Kommission\n", b"de", found["de_bk"],
           "https://schiedsgerichtsbarkeit-ns-raubgut.de/media/x.pdf", pdf_folder="rec")
    report(root, "aliu", "karl_haberstock", "[page 1]\nDETAILED INTELLIGENCE REPORT NK 99\n", b"aliu", found["aliu"],
           "https://web.archive.org/web/2017id_/http://example.org/karl_haberstock.pdf")
    report(root, "buehrle", "Monet.H.E.Emden_.Sale_.2023", "[page 1]\nProvenance report\n", b"bu", found["buehrle"],
           "https://buehrle.ch/wp-content/uploads/2024/09/Monet.pdf")
    for log, rows in found.items():
        (logs / f"{log}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    site = "https://www.restitutiecommissie.nl"
    html = root / "records" / "nl_rc" / "html"
    html.mkdir(parents=True)
    (html / "www_restitutiecommissie_nl_advies_nijstad_.html.gz").write_bytes(
        nl_page(f"{site}/advies/nijstad/", f"{site}/en/recommendation/nijstad/", "en", "NK 1759 &#8211; Bergmeer; NK 1759 again; Munich number 1517."))
    (html / "www_restitutiecommissie_nl_en_recommendation_nijstad_.html.gz").write_bytes(
        nl_page(f"{site}/en/recommendation/nijstad/", f"{site}/advies/nijstad/", "nl", "NK 1759 &#8211; Mountain lake."))
    (html / "www_restitutiecommissie_nl_en_recommendation_alone_.html.gz").write_bytes(
        nl_page(f"{site}/en/recommendation/alone/", f"{site}/advies/not-saved/", "nl", "No Dutch page was saved."))
    ru = root / "records" / "ru_lostart" / "html"
    ru.mkdir(parents=True)
    ru.joinpath("aaaa.html.gz").write_bytes(ru_page("Книга 2", [("37817", "Архив"), ("2706/19051", "Альбом")], "1 - 3 из 3"))
    ru.joinpath("bbbb.html.gz").write_bytes(ru_page("Книга 2", [("37817", "Архив"), ("2706/19051", "Альбом"), ("37415", "Комитет")], "1 - 3 из 3"))
    (logs / "ru.jsonl").write_text(json.dumps({"p": "/catalog/ru/tom4/2608/", "status": 200, "file": "aaaa"}) + "\n", encoding="utf-8")
    (root / "records" / "na_snk" / "2.08.42.xml").write_text(EAD, encoding="utf-8")
    (root / "records" / "nepip" / "NEPIP-list.xlsx").write_bytes(xlsx(NEPIP_ROWS))
    (root / "records" / "openartdata" / "red-flag-names.html").write_text(OAD, encoding="utf-8")
    getty = root / "records" / "getty" / "raw"
    getty.mkdir(parents=True)
    (getty / "sales_catalogs.README.md").write_text(
        "# Sales\n\n## License\n\nThe Sales Catalogs dataset is offered under the Creative Commons CC0 1.0 (test).\n", encoding="utf-8")
    (getty / "sales_descriptions.csv").write_text(csv_text([DESCRIPTION_HEADER,
        ["D-1", "1938/03/09", "1938", "Haus Weinmüller", "München", "Gemälde alter Meister", "https://example.org/d1", ""],
        ["B-2", "1801/02/03", "1801", "Lavaut", "Gent", "", "", ""]]), encoding="utf-8")
    (getty / "sales_catalogs_info.csv").write_text(csv_text([COPY_HEADER,
        ["D-1", "SKD", "", "Yes", "", "Annot. in pencil", "", ""], ["D-1", "SKD", "", "No", "", "", "", ""],
        ["D-1", "GRI", "I", "Yes", "prices", "", "", ""]]), encoding="utf-8")
    return root


def read(root: Path):
    counts: collections.Counter = collections.Counter()
    hashes: dict = {}
    versions = list(D.document_versions(root, hashes, counts))
    return versions, counts, hashes


def strip(counts):
    return {k[len(D.COUNT_PREFIX):]: v for k, v in counts.items()}


def test_every_file_and_row_is_counted_as_used_or_left_out_by_name(tmp_path):
    versions, counts, hashes = read(documents_world(tmp_path))
    c = strip(counts)
    assert all(k.startswith(D.COUNT_PREFIX) for k in counts)
    assert (c["uk_sap_pdfs_held"], c["uk_sap_texts_read"], c["uk_sap_document"], c["uk_sap_left_out_pdf_without_text"]) == (2, 1, 1, 1)
    assert (c["at_beirat_document"], c["de_bk_document"], c["aliu_document"], c["buehrle_document"]) == (2, 1, 1, 1)
    assert c["nl_rc_pages_read"] == c["nl_rc_document"] == 3 and c["nl_rc_english_joined_to_dutch"] == 1
    assert c["nl_rc_english_without_dutch_page_read"] == 1
    assert c["ru_lostart_object_rows_read"] == c["ru_lostart_object"] + c["ru_lostart_left_out_object_listed_again"] == 5
    assert (c["ru_lostart_object"], c["ru_lostart_pages_listing_fewer_objects_than_stated"], c["ru_lostart_pages_without_address"]) == (3, 1, 1)
    assert c["na_snk_units_read"] == c["na_snk_unit"] == 5 and c["na_snk_units_sharing_a_number_with_a_sibling"] == 1
    assert c["na_snk_units_numbered_by_position"] == 1
    assert c["nepip_rows_read"] == c["nepip_row"] == 3 and c["nepip_rows_sharing_museum_and_accession"] == 1
    assert c["openartdata_lines_read"] == c["openartdata_name"] + c["openartdata_country_headings"] + c["openartdata_lines_joined_to_the_entry_above"] == 7
    assert c["getty_description_rows_read"] == c["getty_sale_description"] == 2
    assert c["getty_copy_rows_read"] == c["getty_catalogue_copy"] == 3 and c["getty_copy_rows_sharing_owner_and_copy"] == 1
    assert c["held_document"] == len(versions)
    assert c["uk_sap_nul_characters_replaced"] == 1 and not any("\x00" in b.text for v in versions for b in v.blocks)
    assert not [k for k in c if k.endswith("_folder_missing") or k.endswith("_file_missing")]
    assert set(hashes) == {key for key, _ in D.files(tmp_path)}


def test_ids_are_unique_and_prefixed_by_source(tmp_path):
    versions, _, _ = read(documents_world(tmp_path))
    assert len({(v.entity, v.version) for v in versions}) == len(versions)
    assert all(v.entity.startswith(PREFIXES) for v in versions)
    assert all(v.issued_at and v.title.strip() for v in versions)


def test_a_report_keeps_its_pages_its_address_and_its_terms(tmp_path):
    versions, _, _ = read(documents_world(tmp_path))
    uk = next(v for v in versions if v.entity == "uk_sap:5a74f57140f0")
    assert [b.key for b in uk.blocks] == ["title", "p1", "p2"] and "REPORT OF THE PANEL" in uk.blocks[1].text
    doc = uk.values[0].payload
    assert doc["url"] == "https://assets.publishing.service.gov.uk/media/5a74f57140f0b6/0063.pdf"
    assert doc["licence_note"] == "Open Government Licence v3.0 (test)" and doc["terms_care"] == "test care"
    assert doc["source_url"] == "https://example.org/uk_sap" and doc["pages"] == "2"
    austrian = {v.version: v for v in versions if v.entity == "at_beirat:Bauer_Otto_2004-06-22"}
    assert set(austrian) == {"de", "en"}
    de_bk = next(v for v in versions if v.entity.startswith("de_bk:"))
    assert de_bk.entity == "de_bk:0QS2QbApdrJvRzbv" and de_bk.values[0].payload["url"].endswith("x.pdf")


def test_dutch_and_english_advice_share_one_entity(tmp_path):
    versions, _, _ = read(documents_world(tmp_path))
    pair = {v.version: v for v in versions if v.entity == "nl_rc:/advies/nijstad/"}
    assert set(pair) == {"nl", "en"}
    assert pair["en"].values[0].payload["other_language_url"] == "https://www.restitutiecommissie.nl/advies/nijstad/"
    assert "Bergmeer" in pair["nl"].blocks[1].text and "var x" not in pair["nl"].blocks[1].text
    assert any(v.entity == "nl_rc:/en/recommendation/alone/" and v.version == "en" for v in versions)


def test_a_ruling_keeps_each_number_it_names_with_its_words_and_a_report_does_not(tmp_path):
    versions, counts, _ = read(documents_world(tmp_path))
    numbers = {v.entity + "|" + v.version: [(x.payload["kind"], x.payload["number_verbatim"], x.payload["times_named"])
                                             for x in v.values if x.name == "ruling_number"] for v in versions}
    assert numbers["nl_rc:/advies/nijstad/|nl"] == [("munich", "1517", 1), ("nk", "NK 1759", 2)]
    assert numbers["uk_sap:5a74f57140f0|report"] == [("inventory", "1985.3", 1), ("nk", "NK 1234", 1)]
    assert numbers["at_beirat:Bauer_Otto_2004-06-22|de"] == [("inventory", "1939/0048", 1), ("munich", "46491", 1)]
    assert numbers["aliu:karl_haberstock|report"] == []
    first = next(x.payload for v in versions if v.entity == "uk_sap:5a74f57140f0" for x in v.values if x.name == "ruling_number")
    assert "inv. no. 1985.3" in first["words_around"] and first["block"] == "p2" and first["basis"] == "read from the text by pattern"


def test_a_lost_object_listed_on_two_pages_is_one_record(tmp_path):
    versions, _, _ = read(documents_world(tmp_path))
    objects = {v.entity: v.values[0].payload for v in versions if v.doc_kind == "ru_lostart_object"}
    assert set(objects) == {"ru_lostart:object:37817", "ru_lostart:object:2706/19051", "ru_lostart:object:37415"}
    one = objects["ru_lostart:object:37817"]
    assert one["page_url"] == "https://www.lostart.ru/catalog/ru/tom4/2608/" and one["inventory_number"] == "Ж-1"
    assert json.loads(one["fields_verbatim"])["Заглавие / Наименование"] == "Архив"


def test_each_inventory_unit_has_its_path(tmp_path):
    versions, _, _ = read(documents_world(tmp_path))
    units = {v.entity: v.values[0].payload for v in versions if v.doc_kind == "na_snk_unit"}
    assert set(units) == {"na_snk:I", "na_snk:I/1", "na_snk:I/---", "na_snk:I/---#3", "na_snk:I/#4"}
    assert units["na_snk:I/1"]["handle"] == "http://hdl.handle.net/10648/a" and units["na_snk:I/1"]["date_verbatim"] == "1944-1945"
    assert units["na_snk:I/1"]["parent"] == "I"
    assert any(v.entity == "na_snk:inventory" and "Inleiding" in v.blocks[1].text for v in versions)


def test_nepip_rows_keep_their_columns_and_a_changed_header_stops_the_read(tmp_path):
    root = documents_world(tmp_path)
    versions, _, _ = read(root)
    rows = [v for v in versions if v.doc_kind == "nepip_row"]
    assert [(v.entity, v.version) for v in rows][:2] == [("nepip:Ackland Art Museum|2001.13.1", "row:2"),
                                                         ("nepip:Ackland Art Museum|2001.13.1", "row:3")]
    assert rows[2].values[0].payload["url"] == "https://example.org/w" and rows[2].values[0].payload["create_dte"] == "42502.4"
    (root / "records" / "nepip" / "NEPIP-list.xlsx").write_bytes(xlsx([["Museum"], ["A"]]))
    with pytest.raises(D.DocumentsError, match="header"):
        read(root)


def test_a_red_flag_entry_broken_by_a_line_break_stays_one_entry(tmp_path):
    versions, _, _ = read(documents_world(tmp_path))
    names = {v.entity: v.values[0].payload["entry_verbatim"] for v in versions if v.doc_kind == "openartdata_name"}
    assert names["openartdata:GERMANY:Becker, Josef Robert"].endswith("Amhof 37. Dealer, reported to have received objects from occupied countries.")
    assert "openartdata:GERMANY:Abb, Dr Gustav#2" in names and "openartdata:FRANCE:Dequoy, Roger" in names
    assert not [e for e in names if "Dealer, reported" in e or "NARA" in names[e]]


def test_getty_descriptions_and_copies_keep_their_columns_as_written(tmp_path):
    root = documents_world(tmp_path)
    versions, _, _ = read(root)
    sale = {v.version: v.values[0].payload for v in versions if v.entity == "getty-sale:D-1"}
    assert set(sale) == {"description", "copy:SKD::1", "copy:SKD::2", "copy:GRI:I:1"}
    assert sale["description"]["city_of_sale"] == "München" and sale["description"]["url"] == "https://example.org/d1"
    assert "CC0" in sale["description"]["licence_note"] and sale["copy:SKD::1"]["annotation_info"] == "Annot. in pencil"
    assert "portal_url_2" not in sale["description"]
    rows = (root / "records" / "getty" / "raw" / "sales_catalogs_info.csv").read_text(encoding="utf-8")
    (root / "records" / "getty" / "raw" / "sales_catalogs_info.csv").write_text(rows + "D-9,X,,,,,stray,\r\n", encoding="utf-8")
    with pytest.raises(D.DocumentsError, match="unnamed column"):
        read(root)


def test_a_missing_folder_is_counted_not_silent(tmp_path):
    root = documents_world(tmp_path)
    for path in sorted((root / "records" / "buehrle").rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    (root / "records" / "buehrle").rmdir()
    _, counts, _ = read(root)
    assert strip(counts)["buehrle_folder_missing"] == 1 and "doc_buehrle_document" not in counts


def test_documents_change_no_existing_version_count_item_or_selection(tmp_path):
    root, labels, units = world(tmp_path)
    before = rec.read_all(root, labels, units)
    documents_world(root)
    after = rec.read_all(root, labels, units)
    new = [v for v in after.versions if v.entity.startswith(PREFIXES)]
    old = [v for v in after.versions if not v.entity.startswith(PREFIXES) and v.family != "read_summary"]
    assert old == [v for v in before.versions if v.family != "read_summary"] and len(new) == after.counts["doc_held_document"]
    mine = lambda counts: {k: v for k, v in counts.items() if not k.startswith(D.COUNT_PREFIX)}  # noqa: E731
    assert mine(after.counts) == mine(before.counts) and len(mine(before.counts)) > 50
    raw = yaml.safe_load((_paths.ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8"))
    taken = {term["name"] for term in raw["terms"]}
    assert not {x.name for v in new for x in v.values} & (taken | {"owner_name", "read_summary", "sale", "sale_lot"})
    pack = parse_pack(raw)
    assert not [i for i in extract(pack, after.versions, {}).items if i.entity.startswith(PREFIXES)]
    assert list(ownership.version_records(new)) == [] and list(loss_match.subjects_of(new)) == []
    assert [r for v in new for r in owner_index.party_rows(v)] == []
    assert {key for key, _ in D.files(root)} <= set(after.hashes)


def test_the_records_source_admits_every_document_and_a_changed_ruling_changes_its_token(tmp_path):
    root, labels, units = world(tmp_path)
    documents_world(root)
    make = lambda name: adapters.ProvenanceRecords(deployment="provenance", data_root=root, creator_labels=labels,  # noqa: E731
                                                   size_units=units, snapshot=tmp_path / name)
    first = make("a.json.gz").run("r", mode="scope_complete")
    assert first.completed_scope and any("uk_sap" in str(getattr(f, "id", "")) or "uk_sap" in str(getattr(f, "attrs", ""))
                                         for f in first.facts)
    (root / "records" / "de_bk" / "text" / "04_0QS2QbApdrJvRzbv.txt").write_text("[page 1]\nchanged\n", encoding="utf-8")
    assert make("b.json.gz").run("r", mode="scope_complete").applied_raw_token != first.applied_raw_token
