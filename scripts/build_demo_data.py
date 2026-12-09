#!/usr/bin/env python3
"""Build a small, self-contained public-domain demo dataset for Verso.

Generates ``findings.json``, ``records.sqlite``, ``places.sqlite``, and
``translations-en.json`` in the output directory (default: ``demo-data``) so
you can run the full Verso workbench locally without private database access.

Usage::

    uv run python scripts/build_demo_data.py --out demo-data
    VERSO_DATA_DIR=$PWD/demo-data uv run uvicorn services.verso.app:app --port 4174
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

GENERATION = "verso:demo:2026"
EXPORTED_AT = "2026-01-01T00:00:00Z"

PLACES = [
    ("paris", "Paris", 48.8566, 2.3522, "FR", "town", "Q90", None),
    ("drouot", "Hôtel Drouot, Paris", 48.8727, 2.3418, "FR", "site", "Q3145483", None),
    ("louvre", "Louvre, Paris", 48.8606, 2.3376, "FR", "museum", "Q19675", None),
    ("orsay", "Musée d'Orsay, Paris", 48.8600, 2.3266, "FR", "museum", "Q23402", None),
    ("grenoble", "Grenoble", 45.1885, 5.7245, "FR", "town", "Q1289", None),
    ("brest", "Brest", 48.3904, -4.4861, "FR", "town", "Q12193", None),
    ("munich", "Munich", 48.1351, 11.5820, "DE", "town", "Q1726", None),
    ("ccp-munich", "Munich Central Collecting Point", 48.1456, 11.5672, "DE", "collecting", "Q571767",
     "Allied collecting point where recovered artworks were catalogued and restituted after WWII."),
    ("aussee", "Alt Aussee", 47.6386, 13.7633, "AT", "depot", "Q1635896",
     "Austrian salt mine used as a wartime art repository."),
    ("berlin", "Berlin", 52.5200, 13.4050, "DE", "town", "Q64", None),
    ("london", "London", 51.5072, -0.1276, "GB", "town", "Q84", None),
    ("new-york", "New York", 40.7128, -74.0060, "US", "town", "Q60", None),
    ("pittsburgh", "Pittsburgh", 40.4406, -79.9959, "US", "town", "Q1342", None),
    ("washington", "Washington", 38.9072, -77.0369, "US", "town", "Q61", None),
    ("nga", "National Gallery of Art, Washington", 38.8913, -77.0200, "US", "museum", "Q214867", None),
]

LAYERS = {
    "depot": "Wartime depots and collecting points",
    "museum": "Museums now",
    "owner": "Owners and dealers",
    "exit": "Sent from collecting points",
}


def _num(kind: str, verbatim: str, how: str = "stated", norm: str | None = None, sentence: str | None = None) -> dict:
    out = {"kind": kind, "norm": norm or verbatim, "verbatim": verbatim, "how": how}
    if sentence:
        out["sentence"] = sentence
    return out


def _record(
    rid: str,
    kind: str,
    kind_label: str,
    title: str,
    artist: str | None,
    source: dict,
    fields: list[dict],
    numbers: list[dict],
    compare: dict,
    size: list[list[float]] | None = None,
    chain: dict | None = None,
    checks: list[dict] | None = None,
) -> dict:
    return {
        "id": rid,
        "kind": kind,
        "kind_label": kind_label,
        "title": title,
        "artist": artist,
        "source": source,
        "fields": fields,
        "numbers": numbers,
        "compare": compare,
        "images": [],
        "reading": [],
        "chain": chain,
        "checks": checks or [],
        "size": size or [],
        "image_note": None,
        "unit": title,
    }


def _stop(
    record_id: str,
    step: int,
    layer: str,
    status: str,
    place_id: str | None,
    written: str | None,
    words: str,
    field: str,
    how: str,
    *,
    reason: str | None = None,
    lang: str = "en",
    y0: int | None = None,
    y1: int | None = None,
    date_words: str | None = None,
    date_how: str | None = None,
    stated_from: int | None = None,
    stated_to: int | None = None,
    country: str | None = None,
    together: int = 0,
) -> tuple:
    return (
        record_id, step, layer, status, place_id, written, words, field, how,
        reason, lang, y0, y1, date_words, date_how, stated_from, stated_to, country, together,
    )


def build_demo(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "images").mkdir(exist_ok=True)

    # 1. Findings bundle (findings.json)
    checks = [
        {
            "key": "notice-munich-number",
            "slug": "munich-number",
            "name": "French notice vs. Munich CCP property card",
            "question": "Does the Munich collecting point number cited in a French MNR notice match the subject on that Munich property card?",
            "compares": ["French MNR notice", "NARA Munich CCP property card"],
            "caution": "A discrepancy is a research lead, not proof of an error in either source.",
            "coverage": False,
            "counts": {"finding": 1, "pass": 1, "could_not_check": 0, "out_of_scope": 0},
            "asked": 2,
            "decided": 2,
            "could_not_check": [],
        },
        {
            "key": "number-size",
            "slug": "size",
            "name": "Dimensions agreement across linked records",
            "question": "Do linked museum/notice records and collecting point cards agree on painting dimensions within 2 cm?",
            "compares": ["French MNR notice", "NARA Munich CCP property card"],
            "caution": "Frame vs. stretcher measurements can differ by several centimetres.",
            "coverage": False,
            "counts": {"finding": 0, "pass": 2, "could_not_check": 0, "out_of_scope": 0},
            "asked": 2,
            "decided": 2,
            "could_not_check": [],
        },
    ]

    findings = [
        {
            "id": "number-MNR00234",
            "check": "notice-munich-number",
            "artifact": "notice:MNR00234",
            "title": "Portrait du prince Adalbert",
            "artist": "Franz Krüger",
            "summary": "Notice MNR 234 cites Munich number 1758, but NARA property card 1758 describes 'Landscape with Castle' (191 × 130 cm). Property card 769 matches 'Portrait of Prince Adalbert' (104.5 × 132 cm).",
            "note": "Illustrative demo finding based on public-domain cataloguing discrepancies.",
            "sides": [
                {
                    "label": "French MNR notice (MNR 234)",
                    "record": "notice:MNR00234",
                    "facts": [
                        {"label": "Title", "value": "Portrait du prince Adalbert"},
                        {"label": "Cited Munich no.", "value": "1758"},
                        {"label": "Dimensions", "value": "H. 1,31 ; La. 1,04 m."},
                    ],
                    "images": [],
                },
                {
                    "label": "NARA property card (Munich 1758)",
                    "record": "card:167367420",
                    "facts": [
                        {"label": "Subject", "value": "Landscape with Castle"},
                        {"label": "Munich no.", "value": "1758 Aussee 1557"},
                        {"label": "Dimensions", "value": "191 × 130 cm"},
                    ],
                    "images": [],
                },
            ],
        }
    ]

    artifacts = [
        {
            "id": "notice:MNR00234",
            "title": "Portrait du prince Adalbert",
            "findings": ["number-MNR00234"],
            "checks": [
                {"check": "notice-munich-number", "outcome": "finding",
                 "reason": "Munich 1758 card describes a different subject and size than MNR 234."}
            ],
            "photo_links": [],
        }
    ]

    bundle = {
        "format": 1,
        "generation": GENERATION,
        "exported_at": EXPORTED_AT,
        "lead": "A finding is a lead for a provenance researcher to verify against primary sources.",
        "hand_read": "Verified against published archive transcriptions.",
        "machine_reading": "Machine-extracted fields may contain OCR errors; verify against the original card.",
        "photo_link_label": "Demo sample link",
        "records": [],
        "checks": checks,
        "findings": findings,
        "artifacts": artifacts,
        "photo_links": [],
    }
    (out_dir / "findings.json").write_text(json.dumps(bundle, indent=2), encoding="utf-8")

    # 2. Records SQLite (records.sqlite)
    rec_db = out_dir / "records.sqlite"
    if rec_db.exists():
        rec_db.unlink()
    db = sqlite3.connect(rec_db)
    db.executescript(
        """
        create table meta(key text primary key, value text);
        create table records(id text primary key, kind text, title text, artist text, source text, thumb text, body text);
        create table numbers(kind text, norm text, verbatim text, how text, record_id text, sentence text);
        create table confirmed(a text, b text, kind text, label text);
        create table finding_records(finding text, record_id text, position integer);
        create virtual table search using fts5(
            record_id unindexed, title, people, numbers, text,
            tokenize="unicode61 remove_diacritics 2"
        );
        """
    )

    records_data = [
        (
            _record(
                "notice:MNR00188", "notice", "French MNR notice",
                "Le Port de Trouville", "Eugène Boudin",
                {"name": "POP / Rose-Valland MNR", "ref": "MNR 188",
                 "url": "https://pop.culture.gouv.fr/notice/mnr/MNR00188"},
                [
                    {"label": "Title", "value": "Le Port de Trouville"},
                    {"label": "Artist", "value": "Eugène Boudin"},
                    {"label": "Localisation", "value": "Musée de Grenoble"},
                ],
                [_num("mnr", "MNR 188", norm="188"),
                 _num("munich", "4833", "extracted", sentence="enregistré au Central Collecting Point de Munich sous le numéro 4833")],
                {"title": ["Le Port de Trouville"], "artist": ["Eugène Boudin"], "munich": ["4833"], "mnr": ["MNR 188"]},
                size=[[40.0, 55.0]],
                chain={
                    "kind": "steps", "label": "Ownership history",
                    "entries": [
                        {"step": {"year": 1923, "text": "Vente Raynaly, Hôtel Drouot, Paris"}},
                        {"step": {"year": 1928, "text": "Christie's, London"}},
                        {"step": {"year": 1943, "text": "Acquired by Maria Almas Dietrich, Paris"}},
                        {"step": {"year": 1946, "text": "Repatriated from Munich CCP to France"}},
                        {"step": {"year": 1951, "text": "Attributed to the Louvre and deposited at Musée de Grenoble"}},
                    ],
                },
            ),
            "Eugène Boudin Maria Almas Dietrich Cornelius Postma",
            "MNR 188 4833",
            "Le Port de Trouville Hôtel Drouot Paris Londres Munich Grenoble",
        ),
        (
            _record(
                "card:167412168", "card", "National Archives card",
                "Harbor at Trouville", "Eugène Boudin",
                {"name": "US National Archives (RG 260)", "ref": "NAID 167412168",
                 "series": "Munich accession cards",
                 "url": "https://catalog.archives.gov/id/167412168"},
                [
                    {"label": "Munich no.", "value": "4833"},
                    {"label": "Depot", "value": "Alt Aussee"},
                    {"label": "Arrival", "value": "19.7.45"},
                    {"label": "OCR adapter", "value": "qwen25-vl-7b-munich-lora"},
                    {"label": "OCR artist", "value": "Boudin, Eugène"},
                    {"label": "OCR title", "value": "Harbor at Trouville"},
                    {"label": "OCR munich no", "value": "4833"},
                    {"label": "OCR depot", "value": "Alt Aussee"},
                    {"label": "OCR arrival date", "value": "19.7.45"},
                    {"label": "Presumed owner (OCR)", "value": "France (Paris)"},
                ],
                [_num("munich", "4833"), _num("naid", "167412168")],
                {"title": ["Harbor at Trouville"], "artist": ["Boudin"], "munich": ["4833"], "size": ["40 × 55 cm"]},
                size=[[40.0, 55.0]],
            ),
            "Eugène Boudin",
            "4833 167412168",
            "Munich accession card Aussee Harbor at Trouville",
        ),
        (
            _record(
                "notice:MNR00234", "notice", "French MNR notice",
                "Portrait du prince Adalbert", "Franz Krüger",
                {"name": "POP / Rose-Valland MNR", "ref": "MNR 234",
                 "url": "https://pop.culture.gouv.fr/notice/mnr/MNR00234"},
                [
                    {"label": "Title", "value": "Portrait du prince Adalbert"},
                    {"label": "Artist", "value": "Franz Krüger"},
                    {"label": "Dimensions", "value": "H. 1,31 ; La. 1,04 m."},
                    {"label": "Localisation", "value": "Musée des Beaux-Arts, Brest"},
                ],
                [
                    _num("mnr", "MNR 234", norm="234"),
                    _num("munich", "1758", "extracted", sentence="1758 : numéro du Central Collecting Point"),
                    _num("linz", "2225"),
                    _num("wikidata", "Q1", norm="q1"),
                ],
                {
                    "title": ["Portrait du prince Adalbert"],
                    "artist": ["KRUGER Franz"],
                    "munich": ["1758"],
                    "linz": ["2225"],
                    "size": ["H. 1,31 ; La. 1,04 m."],
                },
                size=[[131.0, 104.0]],
                checks=[
                    {"check": "notice-munich-number", "outcome": "finding",
                     "finding": "number-MNR00234",
                     "summary": "Cited Munich number 1758 describes a different painting on the NARA card."},
                    {"check": "dealer-named", "outcome": "finding",
                     "mentions": [{"name": "Haberstock", "persecuted": False}]},
                ],
            ),
            "Franz Krüger Karl Haberstock Maria Almas Dietrich",
            "MNR 234 1758 2225 Q1",
            "Portrait du prince Adalbert Paris Munich Linz Louvre Brest",
        ),
        (
            _record(
                "card:167367408", "card", "National Archives card",
                "Portrait of Prince Adalbert", "Franz Krüger",
                {"name": "US National Archives (RG 260)", "ref": "NAID 167367408",
                 "series": "Munich accession cards",
                 "url": "https://catalog.archives.gov/id/167367408"},
                [
                    {"label": "Munich no.", "value": "769 Aussee 678"},
                    {"label": "Linz no.", "value": "2225/996 (machine reading)"},
                    {"label": "Dimensions", "value": "104.5 × 132 cm"},
                    {"label": "OCR adapter", "value": "qwen25-vl-7b-munich-lora"},
                    {"label": "OCR artist", "value": "Krüger, Franz"},
                    {"label": "OCR title", "value": "Portrait of Prince Adalbert"},
                    {"label": "OCR munich no", "value": "769 / Aussee 678"},
                    {"label": "OCR linz no", "value": "2225"},
                    {"label": "OCR depot", "value": "Alt Aussee"},
                    {"label": "History / ownership (OCR)", "value": "Acquired via Karl Haberstock for Sonderauftrag Linz; recovered Alt Aussee 1945."},
                ],
                [
                    _num("munich", "769 Aussee 678", norm="769"),
                    _num("linz", "2225/996", "machine", norm="2225"),
                    _num("naid", "167367408"),
                ],
                {
                    "title": ["Portrait of Prince Adalbert"],
                    "artist": ["Krüger"],
                    "munich": ["769 Aussee 678"],
                    "linz": ["2225/996 (machine reading)"],
                    "size": ["104.5 × 132 cm"],
                },
                size=[[104.5, 132.0]],
            ),
            "Franz Krüger",
            "769 678 2225 167367408",
            "Portrait of Prince Adalbert Aussee Munich France",
        ),
        (
            _record(
                "card:167367420", "card", "National Archives card",
                "Landscape with Castle", "Anonymous",
                {"name": "US National Archives (RG 260)", "ref": "NAID 167367420",
                 "series": "Munich accession cards",
                 "url": "https://catalog.archives.gov/id/167367420"},
                [
                    {"label": "Munich no.", "value": "1758 Aussee 1557"},
                    {"label": "Dimensions", "value": "191 × 130 cm"},
                    {"label": "OCR adapter", "value": "qwen25-vl-7b-munich-lora"},
                    {"label": "OCR title", "value": "Landscape with Castle"},
                    {"label": "OCR munich no", "value": "1758 / Aussee 1557"},
                    {"label": "OCR depot", "value": "Alt Aussee"},
                ],
                [_num("munich", "1758 Aussee 1557", norm="1758"), _num("naid", "167367420")],
                {"title": ["Landscape with Castle"], "munich": ["1758 Aussee 1557"], "size": ["191 × 130 cm"]},
                size=[[191.0, 130.0]],
                checks=[
                    {"check": "notice-munich-number", "outcome": "finding",
                     "finding": "number-MNR00234",
                     "summary": "Subject and size differ from MNR 234, which cites Munich 1758."},
                ],
            ),
            "",
            "1758 1557 167367420",
            "Landscape with Castle Aussee Munich",
        ),
        (
            _record(
                "wikidata:Q1", "wikidata", "Wikidata item",
                "Portrait of Prince Adalbert", "Franz Krüger",
                {"name": "Wikidata", "ref": "Q1", "url": "https://www.wikidata.org/wiki/Q1"},
                [
                    {"label": "MNR", "value": "MNR00234"},
                    {"label": "Munich CCP", "value": "769"},
                ],
                [_num("wikidata", "Q1", norm="q1"), _num("munich", "769"), _num("mnr", "MNR00234", norm="234")],
                {"title": ["Portrait of Prince Adalbert"], "munich": ["769"], "mnr": ["MNR00234"]},
            ),
            "Franz Krüger",
            "Q1 769 MNR00234",
            "Wikidata Portrait of Prince Adalbert",
        ),
        (
            _record(
                "museum:nga:105", "museum", "Museum catalogue",
                "Interior of a Dutch House", "Pieter de Hooch",
                {"name": "National Gallery of Art", "ref": "1937.1.98",
                 "url": "https://www.nga.gov/collection/art-object-page.105.html"},
                [
                    {"label": "Title", "value": "Interior of a Dutch House"},
                    {"label": "Artist", "value": "Pieter de Hooch"},
                    {"label": "Accession", "value": "1937.1.98"},
                ],
                [_num("accession", "1937.1.98")],
                {"title": ["Interior of a Dutch House"], "artist": ["Pieter de Hooch"]},
            ),
            "Pieter de Hooch Andrew W. Mellon M. Knoedler & Co.",
            "1937.1.98",
            "London New York Pittsburgh Washington National Gallery of Art",
        ),
        (
            _record(
                "museum:orsay:1", "museum", "Museum catalogue",
                "Study of a Riverbank", "Charles-François Daubigny",
                {"name": "Musée d'Orsay", "ref": "RF 1951-1",
                 "url": "https://www.musee-orsay.fr/"},
                [
                    {"label": "Title", "value": "Study of a Riverbank"},
                    {"label": "Artist", "value": "Charles-François Daubigny"},
                ],
                [_num("accession", "RF 1951-1")],
                {"title": ["Study of a Riverbank"], "artist": ["Charles-François Daubigny"]},
            ),
            "Charles-François Daubigny",
            "RF 1951-1",
            "Paris Musée d'Orsay 1940 1951",
        ),
    ]

    kind_counts = [
        {"kind": "card", "label": "National Archives card", "count": 3},
        {"kind": "notice", "label": "French MNR notice", "count": 2},
        {"kind": "museum", "label": "Museum catalogue", "count": 2},
        {"kind": "wikidata", "label": "Wikidata item", "count": 1},
    ]
    meta = {
        "schema": "1",
        "generation": GENERATION,
        "exported_at": EXPORTED_AT,
        "lead": bundle["lead"],
        "machine_reading": bundle["machine_reading"],
        "photo_link_label": bundle["photo_link_label"],
        "counts": json.dumps({"kinds": kind_counts}),
    }
    db.executemany("insert into meta values(?,?)", meta.items())
    for rec, people, numbers_text, text in records_data:
        db.execute(
            "insert into records values(?,?,?,?,?,?,?)",
            (rec["id"], rec["kind"], rec["title"], rec["artist"], json.dumps(rec["source"]), None, json.dumps(rec)),
        )
        db.executemany(
            "insert into numbers values(?,?,?,?,?,?)",
            [(n["kind"], n["norm"], n["verbatim"], n["how"], rec["id"], n.get("sentence")) for n in rec["numbers"]],
        )
        db.execute("insert into search values(?,?,?,?,?)", (rec["id"], rec["title"], people, numbers_text, text))
    db.executemany(
        "insert into finding_records values(?,?,?)",
        [("number-MNR00234", "notice:MNR00234", 0), ("number-MNR00234", "card:167367420", 1)],
    )
    db.commit()
    db.close()

    # 3. Places SQLite (places.sqlite)
    places_db = out_dir / "places.sqlite"
    if places_db.exists():
        places_db.unlink()
    pdb = sqlite3.connect(places_db)
    pdb.executescript(
        """
        create table meta(key text primary key, value text not null);
        create table places(id text primary key, name text, lat real, lon real, country text, kind text, qid text, note text);
        create table stops(
            id integer primary key, record_id text, step integer, layer text, status text, place_id text,
            written text, words text, field text, how text, reason text, lang text,
            y0 integer, y1 integer, date_words text, date_how text, stated_from integer, stated_to integer,
            country text, together integer
        );
        create table joins(a text, b text, kind text, why text);
        create table unresolved(written text, layer text, status text, reason text, n integer);
        """
    )

    fr_drouot = "il est présenté à la vente Raynaly, à l'hôtel Drouot, Paris, le 19 décembre 1923"
    fr_london = "Puis il est présenté à la vente du Captain John Audley Harvey, à Londres, chez Christie's, le 30 mars 1928"
    fr_almas = "Le tableau est acheté 780 000 F à Cornelius Postma, Paris, par Maria Almas Dietrich le 12 novembre 1943"
    fr_ccp_4833 = "Le tableau est enregistré au Central Collecting Point de Munich sous le numéro 4833 ;"
    fr_louvre_51 = "il est attribué au musée du Louvre en 1951 et déposé au musée de Grenoble la même année"

    stops = [
        # Boudin (MNR 188 + Card 167412168)
        _stop("notice:MNR00188", 0, "owner", "placed", "drouot", "hôtel Drouot", fr_drouot, "Historique", "text",
              lang="fr", y0=1923, y1=1923, date_words="1923", date_how="stated", stated_from=1923, stated_to=1923),
        _stop("notice:MNR00188", 1, "owner", "placed", "london", "Londres", fr_london, "Historique", "text",
              lang="fr", y0=1928, y1=1928, date_words="1928", date_how="stated", stated_from=1928, stated_to=1928),
        _stop("notice:MNR00188", 2, "owner", "placed", "paris", "Paris", fr_almas, "Historique", "text",
              lang="fr", y0=1943, y1=1943, date_words="1943", date_how="stated", stated_from=1943, stated_to=1943),
        _stop("notice:MNR00188", 3, "depot", "placed", "ccp-munich", "Central Collecting Point de Munich", fr_ccp_4833,
              "Historique", "text", lang="fr", y0=1945, y1=1951, date_words="No date", date_how="place"),
        _stop("notice:MNR00188", 4, "owner", "placed", "louvre", "musée du Louvre", fr_louvre_51, "Historique", "text",
              lang="fr", y0=1951, y1=1951, date_words="1951", date_how="stated", stated_from=1951, stated_to=1951),
        _stop("notice:MNR00188", 5, "museum", "placed", "grenoble", "Grenoble", "musée de Grenoble ; Grenoble",
              "Localisation", "field", lang="fr", y0=2026, y1=2026, date_words="Held now", date_how="now"),
        _stop("card:167412168", 0, "depot", "placed", "aussee", "Aussee", "Depot: Aussee", "Depot", "field",
              y0=1943, y1=1945, date_words="By 19.7.45", date_how="by", stated_to=1945),
        _stop("card:167412168", 1, "depot", "placed", "ccp-munich", "Munich accession cards",
              "Series: Munich accession cards", "Series", "series",
              y0=1945, y1=1946, date_words="Arrival 19.7.45", date_how="machine", stated_from=1945, stated_to=1946),

        # Krüger (MNR 234 + Card 167367408)
        _stop("notice:MNR00234", 0, "owner", "placed", "paris", "Paris", "Acquis à Paris en 1941 par Karl Haberstock",
              "Historique", "text", lang="fr", y0=1941, y1=1941, date_words="1941", date_how="stated", stated_from=1941, stated_to=1941),
        _stop("notice:MNR00234", 1, "owner", "placed", "munich", "Munich", "Transféré à Munich en 1942",
              "Historique", "text", lang="fr", y0=1942, y1=1942, date_words="1942", date_how="stated", stated_from=1942, stated_to=1942),
        _stop("notice:MNR00234", 2, "owner", "unresolved", None, "musée de Linz", "Destiné au musée de Linz",
              "Historique", "text", reason="a museum that was planned and never built, so it has no site",
              lang="fr", y0=1942, y1=1942, date_words="1942", date_how="stated", stated_from=1942, stated_to=1942),
        _stop("notice:MNR00234", 3, "depot", "placed", "ccp-munich", "Central Collecting Point de Munich",
              "Enregistré au Central Collecting Point de Munich", "Historique", "text",
              lang="fr", y0=1945, y1=1951, date_words="No date", date_how="place"),
        _stop("notice:MNR00234", 4, "owner", "placed", "louvre", "musée du Louvre",
              "Attribué au musée du Louvre en 1950", "Historique", "text",
              lang="fr", y0=1950, y1=1950, date_words="1950", date_how="stated", stated_from=1950, stated_to=1950),
        _stop("notice:MNR00234", 5, "museum", "placed", "brest", "Brest", "Musée des Beaux-Arts ; Brest",
              "Localisation", "field", lang="fr", y0=2026, y1=2026, date_words="Held now", date_how="now"),
        _stop("card:167367408", 0, "depot", "placed", "aussee", "Aussee", "Depot: Aussee", "Depot", "field",
              y0=1945, y1=1945, date_words="By 25.6.45", date_how="by", stated_to=1945),
        _stop("card:167367408", 1, "depot", "placed", "ccp-munich", "Munich accession cards",
              "Series: Munich accession cards", "Series", "series",
              y0=1945, y1=1949, date_words="Arrival 25.6.45, exit 1949", date_how="machine", stated_from=1945, stated_to=1949),
        _stop("card:167367408", 2, "exit", "broad", None, "France", "Exit 3-6.49 to France", "Exit", "machine",
              reason="France", y0=1949, y1=1949, date_words="3-6.49", date_how="machine", stated_from=1949, stated_to=1949, country="FR"),

        # Card 167367420 (standalone Munich 1758 card)
        _stop("card:167367420", 0, "depot", "placed", "aussee", "Aussee", "Depot: Aussee", "Depot", "field",
              y0=1944, y1=1945, date_words="By 1945", date_how="by", stated_to=1945),
        _stop("card:167367420", 1, "depot", "placed", "ccp-munich", "Munich accession cards",
              "Series: Munich accession cards", "Series", "series",
              y0=1945, y1=1948, date_words="1945 to 1948", date_how="machine", stated_from=1945, stated_to=1948),

        # NGA 105
        _stop("museum:nga:105", 0, "owner", "placed", "london", "London", "Sold September 1916 through M. Knoedler & Co., London",
              "Ownership step: text", "text", y0=1916, y1=1916, date_words="1916", date_how="stated", stated_from=1916, stated_to=1916),
        _stop("museum:nga:105", 1, "owner", "placed", "new-york", "New York", "M. Knoedler & Co., New York",
              "Ownership step: text", "text", y0=1917, y1=1917, date_words="1917", date_how="stated", stated_from=1917, stated_to=1917),
        _stop("museum:nga:105", 2, "owner", "placed", "pittsburgh", "Pittsburgh", "Purchased January 1918 by Andrew W. Mellon, Pittsburgh",
              "Ownership step: text", "text", y0=1918, y1=1918, date_words="1918", date_how="stated", stated_from=1918, stated_to=1918),
        _stop("museum:nga:105", 3, "museum", "placed", "nga", "National Gallery of Art", "Museum: National Gallery of Art",
              "Museum", "field", y0=1937, y1=2026, date_words="Acquired 1937, held now", date_how="now", stated_from=1937, stated_to=1937),

        # Orsay 1
        _stop("museum:orsay:1", 0, "owner", "placed", "paris", "Paris", "Sold to a Paris gallery, 1940",
              "Ownership step: text", "text", y0=1940, y1=1940, date_words="1940", date_how="stated", stated_from=1940, stated_to=1940),
        _stop("museum:orsay:1", 1, "museum", "placed", "orsay", "Musée d'Orsay", "Museum: Musée d'Orsay",
              "Museum", "field", y0=1951, y1=2026, date_words="Acquired 1951, held now", date_how="now", stated_from=1951, stated_to=1951),
    ]

    counts = {
        "places": len(PLACES),
        "statements": {"placed": sum(1 for s in stops if s[3] == "placed"),
                       "broad": sum(1 for s in stops if s[3] == "broad"),
                       "unresolved": sum(1 for s in stops if s[3] == "unresolved")},
        "written_forms": {"placed": sum(1 for s in stops if s[3] == "placed"), "unresolved": 1},
        "joins": 2,
        "by_how": {"text": 11, "field": 8, "series": 3, "machine": 1},
    }
    pmeta = {
        "schema": "1",
        "generation": GENERATION,
        "exported_at": EXPORTED_AT,
        "now": "2026",
        "counts": json.dumps(counts),
        "layers": json.dumps(LAYERS),
        "how": json.dumps({"text": "Read from provenance text", "field": "Structured archive field",
                           "series": "Archive series", "machine": "Machine-read card field"}),
        "measured": json.dumps({"demo": "Public-domain sample export"}),
    }
    pdb.executemany("insert into meta values(?,?)", pmeta.items())
    pdb.executemany("insert into places values(?,?,?,?,?,?,?,?)", PLACES)
    pdb.executemany(
        """insert into stops(
            record_id, step, layer, status, place_id, written, words, field, how,
            reason, lang, y0, y1, date_words, date_how, stated_from, stated_to, country, together
        ) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        stops,
    )
    pdb.executemany(
        "insert into joins values(?,?,?,?)",
        [
            ("notice:MNR00188", "card:167412168", "link",
             "MNR 188 cites Munich collecting point number 4833, matching NARA property card 167412168."),
            ("notice:MNR00234", "card:167367408", "link",
             "Wikidata item Q1 links MNR 234 and Munich number 769, and the dimensions agree within 2 cm."),
        ],
    )
    pdb.execute(
        "insert into unresolved values(?,?,?,?,?)",
        ("musée de Linz", "owner", "unresolved", "a museum that was planned and never built, so it has no site", 1),
    )
    pdb.commit()
    pdb.close()

    # 4. English translations for French sentences (translations-en.json)
    translations = {
        fr_drouot: "Presented at the Raynaly sale at Hôtel Drouot, Paris, on 19 December 1923.",
        fr_london: "Offered at the Captain John Audley Harvey sale at Christie's, London, on 30 March 1928.",
        fr_almas: "Bought for 780,000 francs from Cornelius Postma, Paris, by Maria Almas Dietrich on 12 November 1943.",
        fr_ccp_4833: "Registered at the Munich Central Collecting Point under number 4833.",
        fr_louvre_51: "Attributed to the Louvre in 1951 and deposited at the Musée de Grenoble the same year.",
        "Acquis à Paris en 1941 par Karl Haberstock": "Acquired in Paris in 1941 by Karl Haberstock.",
        "Transféré à Munich en 1942": "Transferred to Munich in 1942.",
        "Destiné au musée de Linz": "Intended for the planned Linz museum.",
        "Enregistré au Central Collecting Point de Munich": "Registered at the Munich Central Collecting Point.",
        "Attribué au musée du Louvre en 1950": "Attributed to the Louvre in 1950.",
    }
    (out_dir / "translations-en.json").write_text(json.dumps(translations, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Built Verso demo export in {out_dir} ({len(records_data)} records, {len(PLACES)} places, {len(stops)} stops)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a public-domain Verso demo export.")
    parser.add_argument("--out", type=Path, default=Path("demo-data"), help="Output directory (default: demo-data)")
    args = parser.parse_args()
    build_demo(args.out)


if __name__ == "__main__":
    main()
