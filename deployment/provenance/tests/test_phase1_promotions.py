"""Tests for Phase 1 & Phase 4 provenance promotions:
- NGA, Mia, Smithsonian, Yale LUX open-data painting promotion into museum_painting + ownership_event
- Restitution commission rulings (ruling_links) + owner_index integration
- LoRA-extracted NARA card fields preference in ownership.card_fields
- German Lost Art Foundation (lostart.de) connector
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from okg.substrate.library.sources.document_versions import (
    DocumentBlock,
    DocumentValue,
    DocumentVersion,
)
from provenance_sources import (
    lostart_de,
    open_museum_promotion as omp,
    owner_index,
    ownership,
    ruling_links,
)


def test_parse_english_provenance_steps_handles_dealers_and_dates():
    text = (
        "Collection of Julius Böhler, Munich, 1938; "
        "sold to Galerie Karl Haberstock, Berlin, 1941-42; "
        "bequest of Jane Doe, 1965."
    )
    steps = omp.parse_english_provenance_steps(text)
    assert len(steps) == 3
    assert steps[0]["start_year"] == 1938
    assert steps[0]["party_role"] == "dealer"
    assert steps[1]["start_year"] == 1941
    assert steps[1]["end_year"] == 1942
    assert steps[1]["event_type"] == "sale"
    assert steps[1]["party_role"] == "dealer"
    assert steps[2]["event_type"] == "bequest"
    assert steps[2]["start_year"] == 1965


def test_promote_nga_and_mia_paintings_and_skip_non_paintings():
    counts: collections.Counter = collections.Counter()
    nga_painting = {
        "objectid": "101",
        "classification": "Painting",
        "title": "Landscape with Ruins",
        "displaydate": "1655",
        "dimensions": "overall: 24 x 30 in.",
        "provenance_verbatim": "With Wildenstein & Co., Paris, 1937; gift of Paul Mellon, 1985.",
        "constituents": json.dumps([
            {"role": "artist", "constituent": {"forwarddisplayname": "Jacob van Ruisdael"}}
        ]),
        "terms_note": "CC0",
    }
    res = omp.promote_nga_record(nga_painting, counts)
    assert res is not None
    attrs, events = res
    assert attrs["institution"] == "National Gallery of Art, Washington"
    assert attrs["artist_names"] == ["Jacob van Ruisdael"]
    assert attrs["end_year"] == 1655
    assert attrs["height_cm"] == "60.96"
    assert attrs["width_cm"] == "76.2"
    assert len(events) == 2

    assert omp.promote_nga_record({"objectid": "102", "classification": "Photograph"}, counts) is None
    assert counts["nga_promoted_left_out_not_painting"] == 1

    mia_dup = {"object_id": "55", "copy_place": "other_folder", "classification": "Paintings"}
    assert omp.promote_mia_record(mia_dup, counts) is None
    assert counts["mia_promoted_left_out_duplicate_copy"] == 1

    mia_ok = {
        "object_id": "55",
        "copy_place": "own_folder",
        "classification": "Paintings",
        "artist": "Max Beckmann",
        "title": "Still Life",
        "dated": "1929",
        "dimension": "60 x 80 cm",
        "provenance": "Galerie Alfred Flechtheim, Berlin, 1930; Museum purchase, 1951.",
    }
    res2 = omp.promote_mia_record(mia_ok, counts)
    assert res2 is not None
    assert res2[0]["end_year"] == 1929
    assert len(res2[1]) == 2


def test_promote_smithsonian_and_yale():
    counts: collections.Counter = collections.Counter()
    sm = {
        "record_id": "saam_1980.1",
        "unit": "saam",
        "title": "Harbor Scene",
        "provenance_verbatim": "Estate of John Smith, 1940",
        "content": json.dumps({
            "indexedStructured": {"object_type": ["Painting"], "date": ["1912"]},
            "freetext": {
                "name": [{"label": "Artist", "content": "Childe Hassam"}],
                "physicalDescription": [{"content": "oil on canvas, 50 x 70 cm"}],
                "date": [{"content": "1912"}],
                "creditLine": [{"content": "Gift, 1980"}],
            },
        }),
    }
    res = omp.promote_smithsonian_record(sm, counts)
    assert res is not None
    assert res[0]["institution"] == "Smithsonian (SAAM)"
    assert res[0]["artist_names"] == ["Childe Hassam"]
    assert res[0]["end_year"] == 1912

    yale = {
        "record_id": "abc-123",
        "label": "Portrait of a Lady",
        "classified_as": json.dumps(["Paintings"]),
        "makers": json.dumps([{"role": ["Artist"], "carried_out_by": ["Frans Hals"]}]),
        "statements": json.dumps([
            {"classified_as": ["Date"], "content": "ca. 1635"},
            {"classified_as": ["Dimensions"], "content": "75 x 60 cm"},
        ]),
        "provenance_verbatim": "Collection of Baron Rothschild, Paris, until 1940; Yale University Art Gallery, 1955.",
    }
    res_y = omp.promote_yale_record(yale, counts)
    assert res_y is not None
    assert res_y[0]["artist_names"] == ["Frans Hals"]
    assert res_y[0]["end_year"] == 1635
    assert len(res_y[1]) == 2


def test_ruling_links_and_owner_index_ruling_rows():
    counts: collections.Counter = collections.Counter()
    doc = DocumentVersion(
        entity="nl_rc:rc-1-99",
        family="en",
        version="v1",
        issued_at="2026-11-06T00:00:00Z",
        doc_kind="nl_rc_advice",
        title="Advice RC 1.99",
        blocks=[DocumentBlock("body", "text", "The painting (NK 1412, Munich 9435) was sold through Galerie Jacques Goudstikker in 1940.", {})],
        values=[
            DocumentValue("doc", "nl_rc_advice", {"url": "https://example.org/rc-1-99", "licence_note": "Public"}),
            DocumentValue("n0", "ruling_number", {"kind": "nk", "number": "NK 1412", "context": "NK 1412"}),
            DocumentValue("n1", "ruling_number", {"kind": "munich", "number": "9435", "context": "Munich 9435"}),
        ],
    )
    promoted = list(ruling_links.promote_ruling_versions([doc], counts))
    assert len(promoted) == 1
    assert counts["commission_ruling"] == 1
    assert counts["commission_ruling_nl_rc"] == 1
    payload = promoted[0].values[0].payload
    assert payload["cited_number_count"] == 2
    assert payload["language"] == "en"

    rows = list(owner_index.ruling_rows(promoted[0]))
    assert any("goudstikker" in r.normalised for r in rows)
    assert all(r.how == "ruling" for r in rows)


def test_ownership_card_fields_prefers_lora_fields():
    card = {
        "naid": 167640436,
        "series": "munich_linz",
        "images": [{"extracted_text": "Presumed Owner:\nGARBAGE OCR\nHistory and Ownership:\nNOISY"}],
        "lora_fields": {
            "presumed_owner": "Hans W. Lange, Berlin",
            "history_ownership": "Versteigerung Lange Berlin, 12.5.42",
        },
    }
    segs = ownership.card_fields(card)
    assert len(segs) == 2
    assert segs[0].found_in == "History and Ownership (LoRA OCR)"
    assert "Lange" in segs[0].text
    assert segs[1].found_in == "Presumed Owner (LoRA OCR)"
    assert segs[1].text == "Hans W. Lange, Berlin"


def test_lostart_de_parser_and_versions():
    counts: collections.Counter = collections.Counter()
    rows = [
        {
            "lostart_id": "520144",
            "type": "Suchmeldung",
            "title": "Portrait of a Woman",
            "artist": "Max Liebermann",
            "dimensions": "65,5 x 52 cm",
            "provenance": "Formerly in the collection of Dr. Ernst G., Berlin.",
            "reporter": "Heirs of Dr. Ernst G.",
        },
        {
            "id": "520145",
            "type": "Fundmeldung",
            "title": "Still Life",
            "artist": ["Lovis Corinth"],
            "munich_no": "9435",
        },
        {"id": "520144", "title": "Duplicate"},
        {"title": "Missing id"},
    ]
    versions = list(lostart_de.load_lostart_versions(rows, counts))
    assert len(versions) == 2
    assert counts["lostart_de_record"] == 2
    assert counts["lostart_de_search"] == 1
    assert counts["lostart_de_found"] == 1
    assert counts["lostart_de_left_out_repeated"] == 1
    assert counts["lostart_de_left_out_no_id"] == 1
    p0 = versions[0].values[0].payload
    assert p0["height_cm"] == "65.5"
    assert p0["width_cm"] == "52"
    assert "researcher to read" in p0["claim_label"]


def test_lostart_search_html_parser():
    sample_html = """
    <article class="teaser teaser--image-left background-secondary">
      <div class="teaser__image relative">
        <a href="/de/verlust/objekt/rembrandts-vater/57219"></a>
        <div class="overlay-tag font-h4">restituiert</div>
      </div>
      <div class="teaser__title">
        <div class="field field--name-field-report-type field--label-hidden">Suchmeldung</div>
        <h3 class="heading"><a href="/de/verlust/objekt/rembrandts-vater/57219"><span>Rembrandts Vater</span></a></h3>
      </div>
      <div class="teaser__text">
        <div class="field__label">Hersteller/Künstler:in</div><div class="field__item">Dou, Gerrit (Kopie nach)</div>
        <div class="field__label">Objektart</div><div class="field__item">Malerei (allgemein)</div>
      </div>
    </article>
    """
    recs = lostart_de.parse_lostart_search_html(sample_html)
    assert len(recs) == 1
    assert recs[0]["lostart_id"] == "57219"
    assert recs[0]["record_type"] == "search"
    assert recs[0]["title_verbatim"] == "Rembrandts Vater"
    assert recs[0]["artist_verbatim"] == "Dou, Gerrit (Kopie nach)"
    assert recs[0]["object_type_verbatim"] == "Malerei (allgemein)"
    assert recs[0]["status_tag"] == "restituiert"
