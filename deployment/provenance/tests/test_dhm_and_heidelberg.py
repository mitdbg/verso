"""Unit tests for DHM Linz, DHM Munich CCP, and Heidelberg German Sales connectors."""
import collections
import hashlib
import json
from pathlib import Path

from provenance_sources import dhm_databases as DHM
from provenance_sources import heidelberg_sales as HD

LINZ_HTML = """
<table>
  <tr><th>Linz-Nr.:</th><td>02225</td></tr>
  <tr><th>Mü-Nr.:</th><td>00769</td></tr>
  <tr><th>Künstler:</th><td>Krüger, Franz</td></tr>
  <tr><th>Titel:</th><td>Portrait des Prinzen Adalbert</td></tr>
  <tr><th>Gattung:</th><td>Gemälde</td></tr>
  <tr><th>Maße:</th><td>131,5 x 104,0 cm</td></tr>
  <tr><th>Verkäufer:</th><td>Galerie Karl Haberstock, Berlin</td></tr>
  <tr><th>Erwerbungsdatum:</th><td>1941-12-01</td></tr>
  <tr><th>Kaufpreis:</th><td>45.000 RM</td></tr>
  <tr><th>Verbleib:</th><td>Musée des Beaux-Arts, Brest (MNR 234)</td></tr>
</table>
"""

CCP_HTML = """
<table>
  <tr><th>Mü-Nr.:</th><td>4833</td></tr>
  <tr><th>Aussee-Nr.:</th><td>1557</td></tr>
  <tr><th>Künstler:</th><td>Boudin, Eugène</td></tr>
  <tr><th>Titel:</th><td>Le Port de Trouville</td></tr>
  <tr><th>Maße:</th><td>40 x 55 cm</td></tr>
  <tr><th>Bergungsort:</th><td>Alt Aussee</td></tr>
  <tr><th>Eingangsdatum:</th><td>19.07.1945</td></tr>
  <tr><th>Ausgangsdatum:</th><td>30.10.1946</td></tr>
  <tr><th>Empfänger:</th><td>Frankreich</td></tr>
</table>
"""


def test_dhm_linz_and_ccp_parsing_and_document_versions(tmp_path: Path):
    linz = DHM.parse_linz_page(LINZ_HTML, record_id="2225")
    assert linz["linz_no_norm"] == "2225"
    assert linz["munich_no_norm"] == "769"
    assert linz["height_cm"] == "131.5" and linz["width_cm"] == "104"
    assert "Haberstock" in linz["seller_verbatim"]

    ccp = DHM.parse_ccp_page(CCP_HTML, record_id="4833")
    assert ccp["munich_no_norm"] == "4833"
    assert ccp["depot_verbatim"] == "Alt Aussee"
    assert ccp["arrival_date_verbatim"] == "19.07.1945"

    transcripts = DHM.export_ccp_transcripts_for_ocr([ccp])
    assert transcripts["4833"]["artist"] == "Boudin, Eugène"
    assert transcripts["4833"]["depot"] == "Alt Aussee"

    # Snapshot round-trip into AKMON DocumentVersions
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    raw_bytes = CCP_HTML.encode("utf-8")
    (raw_dir / "4833.html").write_bytes(raw_bytes)
    idx = tmp_path / "index.jsonl"
    idx.write_text(json.dumps({
        "record_id": "4833",
        "url": "https://www.dhm.de/datenbank/ccp/?4833",
        "status": 200,
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "fetched_at": "2026-12-08T00:00:00Z",
    }) + "\n", encoding="utf-8")
    counts = collections.Counter()
    versions = list(DHM.load_dhm_versions(database="dhm_ccp", index_path=idx, pages_dir=raw_dir, counts=counts))
    assert len(versions) == 1
    assert versions[0].entity == "dhm-ccp:4833"
    assert versions[0].values[0].name == "dhm_ccp_record"
    assert counts["dhm_ccp_records"] == 1


def test_heidelberg_iiif_manifest_parsing_and_getty_matching(tmp_path: Path):
    manifest = {
        "@id": "https://digi.ub.uni-heidelberg.de/diglit/iiif/lepke1938_05_10/manifest.json",
        "label": "Rudolph Lepke's Kunst-Auctions-Haus: Gemälde alter Meister (Lugt 108412)",
        "license": "https://creativecommons.org/publicdomain/mark/1.0/",
        "metadata": [
            {"label": "Auktionshaus", "value": "Rudolph Lepke"},
            {"label": "Versteigerungsort", "value": "Berlin"},
            {"label": "Datum", "value": "10.05.1938"},
        ],
        "sequences": [{
            "canvases": [
                {"@id": "https://digi.ub.uni-heidelberg.de/diglit/iiif/lepke1938_05_10/canvas/p1",
                 "label": "Title", "images": [{"resource": {"@id": "https://digi.ub.uni-heidelberg.de/iiif/2/p1/full/full/0/default.jpg"}}]},
                {"@id": "https://digi.ub.uni-heidelberg.de/diglit/iiif/lepke1938_05_10/canvas/p2",
                 "label": "Lot 1-5", "images": [{"resource": {"@id": "https://digi.ub.uni-heidelberg.de/iiif/2/p2/full/full/0/default.jpg"}}]},
            ]
        }],
    }
    (tmp_path / "lepke1938_05_10.json").write_text(json.dumps(manifest), encoding="utf-8")
    counts = collections.Counter()
    versions = list(HD.load_heidelberg_versions(tmp_path, counts=counts))
    assert len(versions) == 1
    cat = versions[0].values[0].payload
    assert cat["lugt_norm"] == "108412"
    assert cat["year"] == 1938
    assert cat["page_count"] == 2
    assert cat["pages"][0]["image_url"].startswith("https://digi.ub.uni-heidelberg.de/")

    getty = [
        {"sale_id": "D-1024", "lugt_number": "Lugt 108412", "auction_house": "Rudolph Lepke", "city": "Berlin", "year": 1938},
        {"sale_id": "D-2048", "lugt_number": "99999", "auction_house": "Lempertz", "city": "Cologne", "year": 1940},
    ]
    matched = HD.match_getty_sales([cat], getty)
    assert len(matched) == 1
    assert matched[0]["getty_sale_ids"] == ["D-1024"]
    assert matched[0]["basis"] == "lugt_exact"
    assert matched[0]["status"] == "matched"
