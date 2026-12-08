#!/usr/bin/env python3
"""Export what the provenance checks found as one read-only folder for Atlas.

    OKG_DSN=... PROVENANCE_SNAPSHOT=... PROVENANCE_DATA_ROOT=... \\
      python export_findings.py --generation <id> --out <new folder>

Writing findings back into the graph costs 0.18 GB per 1,000 rows, so this reads
``okg.concord_findings`` in a read-only session and the run's snapshot instead, and writes
``findings.json`` and ``images/`` to a new folder. Atlas serves that folder when
``ATLAS_FINDINGS_DIR`` names it (services/atlas/findings.py). The database is not changed.

Passes and could-not-checks are kept as counts. Only real findings keep their detail.

What the file may hold is fixed here, and ``check_clean`` refuses a file that breaks it:
- no image match score and no number a model read from a photo;
- no image unless it is a National Archives image, carries an open licence that asks for no
  credit, or is CC BY and carries its credit, its file page and its licence. CC BY-SA and any other
  licence stay out. Photos kept only for comparison, such as the French notices', never come in;
- every photo link carries its label.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import html
import json
import os
import re
import shutil
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

FORMAT = 1
STORE = "provenance"
PHOTO_LINK_LABEL = "agrees with one blind model reader, no person checked"
LEAD = "A finding is a lead for a person to read, not a verdict. It does not show that a record is wrong or that a work was looted."
MACHINE_READING = "The National Archives' machine reading of the card. It has errors."

#: Rights that let an image be shown with no credit. SMK writes the public domain mark as its address.
OPEN_RIGHTS = {"public domain": "Public domain", "cc0": "CC0", "pdm-owner": "Public domain mark",
               "https://creativecommons.org/publicdomain/mark/1.0/": "Public domain mark"}
#: CC BY in any version. Shown only with its credit: see ``Images.credit``. CC BY-SA asks for more
#: than a credit and stays out.
CC_BY = re.compile(r"CC BY \d\.\d(?: [a-z]{2})?")
COMMONS_RECORDS = "records/commons_licences.jsonl"
COMMONS_PAGE = "https://commons.wikimedia.org/wiki/File:"
LICENCE_HOST = "https://creativecommons.org/licenses/by/"
#: The page shows these images smaller than the original, and CC BY asks that a change be stated.
CC_BY_CHANGE = "Reduced in size."
#: Under the images folder: photos kept only to compare, which no page shows, whatever a row says of them.
COMPARISON_ONLY = "pop"
LEFT_OUT_IMAGE = "No image shown: its licence is not one these pages can use."
NARA_PREFIX = "US National Archives catalogue"
NARA_RIGHTS = "The catalogue entry read gives no use restriction."
#: Keys that must never reach the file.
FORBIDDEN_KEYS = {"match_score", "score_group", "read_numbers", "reader_sample", "score"}
#: Every field a photo link may carry, so a renamed score cannot pass.
PHOTO_LINK_KEYS = {"id", "qid", "number", "url", "title", "artist", "label", "item_image", "photos", "artifact"}

#: Checks read on a record, through ``export_records.py``, and not listed on the findings page:
#: dealer-named gives a row per record, most of them "not named".
RECORD_ONLY = {"dealer-named": "Named on the 1945-46 investigators' list"}
NOT_SHOWN = frozenset(RECORD_ONLY)
#: The order of the page: the strongest kind of lead first.
CHECKS: dict[str, dict[str, Any]] = {
    "mnr-number-agrees": {
        "slug": "number", "name": "Munich number on French notices",
        "question": "Does the Munich number on a French MNR notice match the number Wikidata states for that work?",
        "compares": ["French MNR notice", "Wikidata"],
        "caution": "The notice's number is an extraction from its text, so a slip can sit on either side or in the reading. "
                   "Each finding is a place to look. Most notices give no number tied to the Munich depot, so nothing can be said about them.",
    },
    "ledger-dates": {
        "slug": "ledger-dates", "name": "Dealer dates against the ledger",
        "question": "Does a museum date its dealer inside the years of the dealer's own stock book entry?",
        "compares": ["Museum history", "Dealer ledger"],
        "caution": "One finding. The museum's text speaks of a consignment some years before the ledger entry, so read both dates closely.",
    },
    "ledger-price": {
        "slug": "ledger-price", "name": "Dealer price against the ledger",
        "question": "Does a dollar price in a museum's history fit a dollar price in the dealer's ledger?",
        "compares": ["Museum history", "Dealer ledger"],
        "caution": "One finding. The ledger figure is a transcription, and no one here has viewed the ledger page.",
    },
    "war-gap": {
        "slug": "war-gap", "name": "Ownership history across 1933 to 1945",
        "question": "Does a museum's ownership history account for 1933 to 1945, for a painting made before 1933 and acquired after 1945?",
        "compares": ["Museum history", "The years 1933 to 1945"],
        "caution": "This check decides very little: most histories leave a step undated or a holder who may simply have kept the work. "
                   "A break can have a plain reason, such as a dealer who held the work. A pass says only that firm dates leave "
                   "at most five of these years uncovered.",
    },
    "number-object-kind": {
        "slug": "kind", "name": "Kind of object",
        "question": "Is the card under a Munich number the same kind of object Wikidata says the item is?",
        "compares": ["Wikidata", "National Archives card"],
        "caution": "In a sample of 14, all 14 disagree as written, but 10 of those were drawings or pastels that Wikidata types as paintings. "
                   "A disagreement here is often about a label, not about which object this is.",
    },
    "number-size": {
        "slug": "size", "name": "Size",
        "question": "Does a size on the card under a Munich number fit the size Wikidata states, within a tolerance?",
        "compares": ["Wikidata", "National Archives card"],
        "caution": "Sizes are read from the machine reading of the card. In a sample of 14, 11 disagree as written and 3 were misreadings of the card.",
    },
    "number-artist": {
        "slug": "artist", "name": "Artist",
        "question": "Does the artist's surname appear in the machine reading of the card under a Munich number?",
        "compares": ["Wikidata", "National Archives card"],
        "caution": "These are weak leads. In a sample of 14, only 4 cards named a different artist. "
                   "The others gave only a school or 'unknown', named the same person another way, or were misread. "
                   "The check looks for a surname as a single word, with accents removed, so a name spelled another way is missed.",
    },
    "number-has-card": {
        "slug": "has-card", "name": "Card held for a number",
        "question": "Is a National Archives card read for a Munich number?",
        "compares": ["Wikidata", "National Archives card"], "coverage": True,
        "caution": "A count of coverage. It cannot find anything. No card read does not mean no card exists.",
    },
}
HAND_READ = ("Sample counts are one hand reading by the people who built these checks, of source records as text. "
             "It is not an independent read.")

#: The check's reason in plain words; a reason not listed stops the export.
REASONS: dict[str, tuple[str, str]] = {
    "no dated dealer step or ledger date": ("could_not_check", "No dated dealer step or ledger date"),
    "no dollar price on both sides": ("could_not_check", "No dollar price on both sides"),
    "no number on one side, or the number read is not ti": ("could_not_check", "No number on one side, or the number read is not tied to the Munich depot"),
    "no named artist or no card text": ("could_not_check", "No named artist, or no card text to read"),
    "no card read for this number": ("could_not_check", "No card read for this number"),
    "no kind on the item or its own cards": ("could_not_check", "No kind of object on the item or its cards"),
    "the item's size was refused": ("could_not_check", "The stated size is in another unit or under 4 cm"),
    "no size on the item or its own cards": ("could_not_check", "No size on the item or its cards"),
    "a step records confiscation in the window": ("could_not_check", "A step records a confiscation in these years, for a person to read"),
    "an undated step may fill the gap": ("could_not_check", "An undated step may fill the break"),
    "no dated step before the war": ("could_not_check", "No usable date at the start of the war years"),
    "the last named holder may have kept it": ("could_not_check", "The last named holder may have kept the work"),
    "a step beside the break could not be read": ("could_not_check", "The wording of a step beside the break could not be read"),
    "no ownership text to read": ("could_not_check", "This record has no ownership text to read"),
    "This record has no ownership text to read": ("could_not_check", "This record has no ownership text to read"),
    "out of scope": ("out_of_scope", "Outside the question: made from 1933 on, acquired by 1945, or no date of making"),
}
RESULT_WORDS = {
    "the dates fit": "The dates fit", "a ledger price fits": "A ledger price fits",
    "a number read from the notice fits the one Wikidata states": "The notice's number fits the one Wikidata states",
    "the artist's name is in a card's text": "The artist's name is in a card's text",
    "a card covers this number in a range": "A card covers this number in a range",
    "a card holds this number": "A card holds this number",
    "a card is the same kind of object": "A card is the same kind of object",
    "a card's size fits": "A card's size fits", "dated steps span 1933 to 1945": "Dated steps span 1933 to 1945",
    "the museum dates the dealer outside the ledger": "The museum dates the dealer outside the ledger",
    "no ledger price fits the museum's": "No ledger price fits the museum's",
    "the number read as the notice's depot number is not the one Wikidata states": "The notice's depot number is not the one Wikidata states",
    "the artist's name is not in the card text": "The artist's name is not in the card's machine reading",
    "the card is another kind of object": "The card is another kind of object",
    "the sizes disagree beyond the tolerance": "The sizes disagree beyond the tolerance",
    "the history leaves a break in 1933 to 1945": "The history leaves a break in 1933 to 1945",
    "This record names someone on the 1945-46 US Art Looting Investigation Unit list. This is a lead for a researcher, not evidence of wrongdoing or looting.":
        "This record names someone on the 1945-46 US Art Looting Investigation Unit list. This is a lead for a researcher, not evidence of wrongdoing or looting",
    "No listed name was found with supporting context. This does not clear the record.":
        "No listed name was found with supporting context. This does not clear the record",
}
SERIES = {
    "munich_accessions": "Munich accession cards", "munich_transfers": "Munich transfer cards",
    "munich_linz": "Munich Linz cards", "munich_restitutions": "Munich restitution cards",
}
UNITS = {"Q174728": "cm", "Q11573": "m", "Q174789": "mm", "Q218593": "in"}


def strip_plugin(reason: str) -> str:
    return re.sub(r"^plugin \w+: ", "", reason)


def plain_reason(reason: str) -> tuple[str, str]:
    """(where it counts, the reader's words) for a reason that decides nothing."""
    text = strip_plugin(reason)
    for start, answer in REASONS.items():
        if text.startswith(start):
            return answer
    raise SystemExit(f"a reason with no plain words: {reason!r}")


def plain_result(reason: str) -> str:
    if reason not in RESULT_WORDS:
        raise SystemExit(f"a result with no plain words: {reason!r}")
    return RESULT_WORDS[reason]


def outcome_words(row: dict[str, Any]) -> tuple[str, str]:
    """(outcome, plain reason) of one row: finding, pass, could_not_check or out_of_scope."""
    outcome = row.get("outcome")
    if outcome in ("finding", "pass"):
        return outcome, plain_result(row.get("reason") or "")
    if outcome == "could_not_check":
        return plain_reason(row.get("reason") or "")
    raise SystemExit(f"an outcome this page cannot word: {outcome!r}")


def tally(rows: Iterable[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Each check's outcome counts, in page order. Every row lands in one count."""
    counts: dict[str, collections.Counter] = {key: collections.Counter() for key in CHECKS}
    reasons: dict[str, collections.Counter] = {key: collections.Counter() for key in CHECKS}
    for check, row in rows:
        if check not in CHECKS:
            raise SystemExit(f"a check with no plain words: {check}")
        outcome, words = outcome_words(row)
        counts[check][outcome] += 1
        if outcome == "could_not_check":
            reasons[check][words] += 1
    out = []
    for key, spec in CHECKS.items():
        c = counts[key]
        finding, passed, unknown, outside = c["finding"], c["pass"], c["could_not_check"], c["out_of_scope"]
        asked = finding + passed + unknown
        out.append({"key": key, "slug": spec["slug"], "name": spec["name"], "question": spec["question"],
                    "compares": spec["compares"], "caution": spec["caution"], "coverage": bool(spec.get("coverage")),
                    "counts": {"finding": finding, "pass": passed, "could_not_check": unknown, "out_of_scope": outside},
                    "asked": asked, "decided": finding + passed,
                    "out_of_scope_reason": REASONS["out of scope"][1] if outside else None,
                    "could_not_check": [{"reason": r, "count": n} for r, n in reasons[key].most_common()]})
    return out


def json_list(text: Any) -> list[str]:
    if not text:
        return []
    value = json.loads(text) if isinstance(text, str) else text
    return [str(v) for v in value] if isinstance(value, list) else []


def clean(text: Any) -> Optional[str]:
    value = str(text).strip() if text is not None else ""
    return value or None


def number_base(number: str) -> str:
    return re.sub(r"\s", "", str(number)).split("/")[0].lstrip("0") or "0"


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")


def size_words(height: Any, width: Any) -> Optional[str]:
    if not height or not width:
        return None
    return f"{height} × {width} cm"


def stated_sizes(raw: Any) -> list[str]:
    """Each height and width as the source gives it, with its unit."""
    try:
        stated = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except ValueError:
        return []
    out = []
    for side, words in (("height", "Height"), ("width", "Width")):
        for amount, unit in stated.get(side) or []:
            out.append(f"{words} {amount} {UNITS.get(unit, '(unit not known)')}")
    return out


def plain_text(markup: Any) -> str:
    """The words of a field Commons writes as HTML."""
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", str(markup or ""))).split()).rstrip(" ,;")


def read_credits(root: Path) -> dict[str, dict[str, str]]:
    """Image path -> what a CC BY image must show, from the Commons records and the downloads' lists.
    A file with no maker or source named, or no licence address, gets nothing, so it is not shown.
    Commons can give the painter as Artist. Unless Artist is a Commons user's page, "Own work" then
    names no one who took the photograph, so that file gets nothing either; nor does the ``<bdi>``
    person form with no credit at all."""
    paths: dict[str, str] = {}
    for manifest in sorted((root / "manifests").glob("commons*.jsonl")):
        with manifest.open(encoding="utf-8") as lines:
            for line in lines:
                row = json.loads(line)
                if str(row.get("id", "")).startswith("commons:") and row.get("out"):
                    paths[row["id"].removeprefix("commons:")] = row["out"]
    out: dict[str, dict[str, str]] = {}
    records = root / COMMONS_RECORDS
    if not records.is_file():
        return out
    with records.open(encoding="utf-8") as lines:
        for line in lines:
            row = json.loads(line)
            licence, name = row.get("licence") or {}, str(row.get("file"))
            said = list(dict.fromkeys(t for t in (plain_text(licence.get("Artist")), plain_text(licence.get("Credit"))) if t))
            url = str(licence.get("LicenseUrl") or "")
            artist, credit = str(licence.get("Artist") or ""), plain_text(licence.get("Credit")).casefold()
            own = credit.startswith(("own work", "self-photographed", "selbst fotografiert", "travail personnel", "eigenes werk"))
            nobody = ("<bdi>" in artist and not credit) or (own and ("<bdi>" in artist or "href=" in artist) and "User:" not in artist)
            if name in paths and said and url.startswith(LICENCE_HOST) and not nobody:
                page = COMMONS_PAGE + urllib.parse.quote(name.replace(" ", "_"))
                out[paths[name]] = {"credit": ". ".join(said), "source_url": page, "licence_url": url}
    return out


class Images:
    """The images a page may show. Copies each allowed file to the bundle, under a name that is its
    content hash, and refuses anything else."""

    def __init__(self, root: Path, out: Optional[Path]):
        self.root, self.out = root, out
        self.files: dict[str, str] = {}
        self.refused: dict[str, str] = {}
        self._credits: Optional[dict[str, dict[str, str]]] = None

    @property
    def left_out(self) -> collections.Counter:
        """How many different files were left out, and why."""
        return collections.Counter(self.refused.values())

    def add(self, path: Optional[str], rights: Optional[str], source: str, caption: str) -> Optional[dict[str, Any]]:
        if not path:
            return None
        target = (self.root / "images" / path).resolve()
        if (self.root / "images" / COMPARISON_ONLY).resolve() in target.parents:
            self.refused[path] = "comparison only"
            return None
        allowed = self.rights(rights)
        if allowed is None:
            self.refused[path] = str(rights)
            return None
        credit = self.credit(path) if CC_BY.fullmatch(allowed) else {}
        if credit is None:
            self.refused[path] = f"{allowed}, no credit held"
            return None
        name = self.files.get(path)
        if name is None:
            if not target.is_file() or (self.root / "images").resolve() not in target.parents:
                self.refused[path] = "file not held"
                return None
            data = target.read_bytes()
            suffix = target.suffix.lower()
            if suffix not in (".jpg", ".jpeg", ".png"):
                self.refused[path] = "not jpeg or png"
                return None
            name = hashlib.sha256(data).hexdigest()[:24] + suffix
            if self.out is not None:
                self.place(target, self.out / "images" / name, data)
            self.files[path] = name
        return {"file": name, "rights": allowed, "source": source, "caption": caption, **credit}

    def credit(self, path: str) -> Optional[dict[str, str]]:
        """What a CC BY image must show with it, or None when the records do not hold it."""
        if self._credits is None:
            self._credits = read_credits(self.root)
        found = self._credits.get(path)
        return {**found, "change": CC_BY_CHANGE} if found else None

    @staticmethod
    def place(held: Path, shown: Path, data: bytes) -> None:
        """Put one image in the bundle. On the same disk it is a second name for the held file, not a second copy:
        the held files are never rewritten, and tens of thousands of scans would otherwise be stored twice."""
        if shown.exists():
            return
        try:
            os.link(held, shown)
        except OSError:
            shown.write_bytes(data)

    @staticmethod
    def rights(rights: Optional[str]) -> Optional[str]:
        text = (rights or "").strip()
        if text.startswith(NARA_PREFIX):
            return NARA_RIGHTS
        return text if CC_BY.fullmatch(text) else OPEN_RIGHTS.get(text.lower())


def wikidata_url(qid: str) -> str:
    return f"https://www.wikidata.org/wiki/{qid}"


def card_view(card: dict[str, Any], images: Images, *, with_text: bool = True) -> dict[str, Any]:
    """One card as the page shows it."""
    naid = str(card["naid"])
    number = clean(card.get("card_number_verbatim"))
    pictures = []
    for i, path in enumerate(json_list(card.get("image_paths")), 1):
        shown = images.add(path, card.get("image_licence"), "National Archives", f"Card {number or naid}, image {i}")
        if shown:
            pictures.append(shown)
    size = size_words(card.get("height_cm"), card.get("width_cm"))
    return {"naid": naid, "url": f"https://catalog.archives.gov/id/{naid}", "series": SERIES.get(card.get("series"), str(card.get("series"))),
            "number": number, "subject": clean(card.get("subject_verbatim")), "classification": clean(card.get("classification_verbatim")),
            "depot": clean(card.get("depot_name")), "size": size, "size_text": clean(card.get("size_verbatim")),
            "range": card.get("match_kind") != "exact", "text": (card.get("card_text") or "").strip() if with_text else None,
            "images": pictures}


def own_cards(number: str, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cards that are this number's own, by the rule the checks use (provenance_checks.values).
    A sub-number such as 909/4 owns only the cards that state 4, and not its siblings' cards. A range
    card is shown only when no exact card exists, and never for a sub-number."""
    exact = [c for c in cards if c.get("match_kind") == "exact"]
    if "/" not in str(number):
        return exact or cards
    sub = str(number).split("/", 1)[1].strip()
    return [c for c in exact if str(c.get("sub_number")) == sub and c.get("sub_basis") == "stated"]


class Records:
    """The snapshot, indexed by entity and version."""

    def __init__(self, versions: list[dict[str, Any]], extra_cards: Optional[Path] = None):
        self.docs: dict[tuple[str, str], dict[str, Any]] = {}
        self.by_kind: dict[tuple[str, str], list[dict[str, Any]]] = collections.defaultdict(list)
        self.photo_links: list[dict[str, Any]] = []
        self.counts: dict[str, Any] = {}
        for doc in versions:
            self.docs[(doc["entity"], doc["version"])] = doc
            self.by_kind[(doc["entity"], doc["doc_kind"])].append(doc)
            if doc["doc_kind"] == "photo_link":
                self.photo_links.append(doc)
        self.extra_cards = extra_cards
        self._extra: Optional[dict[str, list[dict[str, Any]]]] = None

    def value(self, doc: dict[str, Any], key: str) -> dict[str, Any]:
        for v in doc["values"]:
            if v["key"] == key:
                return v["payload"]
        raise KeyError(key)

    def item(self, entity: str, version: str) -> dict[str, Any]:
        return self.value(self.docs[(entity, version)], "item")

    def cards_of(self, number: str) -> list[dict[str, Any]]:
        """The cards under a Munich number. The graph keeps cards only for numbers Wikidata states, so a
        number only a notice names is looked up in the card list the run read."""
        found = self.all_cards(number)
        return own_cards(number, found) if found else self.extra_card_rows(number_base(number))

    def all_cards(self, number: str) -> list[dict[str, Any]]:
        return [self.value(d, "card") for d in self.by_kind.get((f"munich:{number_base(number)}", "property_card"), [])]

    def extra_card_rows(self, base: str) -> list[dict[str, Any]]:
        if self.extra_cards is None or not self.extra_cards.exists():
            return []
        if self._extra is None:
            self._extra = collections.defaultdict(list)
            with self.extra_cards.open(encoding="utf-8") as lines:
                for line in lines:
                    row = json.loads(line)
                    if str(row.get("series", "")).startswith("munich_") and row.get("munich_no"):
                        self._extra[number_base(str(row["munich_no"]))].append(row)
        return [{"naid": r["naid"], "series": r["series"], "card_number_verbatim": r.get("card_number_verbatim"),
                 "match_kind": "exact", "subject_verbatim": r.get("subject_verbatim"),
                 "classification_verbatim": r.get("classification_verbatim"),
                 "depot_name": r.get("depot_name"), "card_text": next((i.get("extracted_text") for i in r.get("images") or []), None),
                 "image_paths": "[]"} for r in self._extra.get(base, [])]

    def wikidata_items_with(self, number: str) -> list[dict[str, Any]]:
        base = number_base(number)
        return [self.value(d, "item") for d in self.by_kind.get((f"munich:{base}", "stated_number"), [])]


def item_side(item: dict[str, Any], images: Images, says: str, *, label: str = "Wikidata", cards: Optional[list] = None) -> dict[str, Any]:
    qid = item["qid"]
    creators = json_list(item.get("creator_name"))
    picture = images.add(item.get("image_path"), item.get("image_licence"), "Wikimedia Commons", item.get("title") or qid)
    facts = [["Item", qid], ["Title", item.get("title")], ["Artist", ", ".join(creators) or None]]
    facts += [["Size as stated", s] for s in stated_sizes(item.get("sizes_verbatim"))]
    facts.append(["Munich number stated", item.get("number_verbatim")])
    return {"label": label, "ref": qid, "url": wikidata_url(qid), "says": says, "quotes": [],
            "facts": [[k, v] for k, v in facts if v], "cards": cards or [], "images": [picture] if picture else [], "others": []}


def cards_side(cards: list[dict[str, Any]], images: Images, says: str, *, number: str) -> dict[str, Any]:
    return {"label": "National Archives card", "ref": f"Under Munich number {number}", "url": None, "says": says,
            "quotes": [], "facts": [], "cards": [card_view(c, images) for c in cards], "images": [], "others": []}


def card_cited(records: Records, row: dict[str, Any]) -> list[dict[str, Any]]:
    """The cards a finding rests on."""
    out = []
    for entity, version, _pos, _kind in (row.get("plug", {}).get("rests_at") or {}).values():
        doc = records.docs.get((entity, version))
        if doc is not None and doc["doc_kind"] == "property_card":
            out.append(records.value(doc, "card"))
    return out


def events_of(doc: dict[str, Any]) -> list[dict[str, Any]]:
    steps = [dict(v["payload"], pos=v["key"]) for v in doc["values"] if v["name"] == "ownership_event"]
    return sorted(steps, key=lambda e: e.get("sequence") or 0)


def date_words(step: dict[str, Any]) -> Optional[str]:
    start, end, qualifier = step.get("start_year"), step.get("end_year"), step.get("date_qualifier")
    if start is None and end is None:
        return None
    span = str(start if start is not None else end) if start == end or start is None or end is None else f"{start} to {end}"
    return f"{qualifier} {span}" if qualifier in ("by", "before", "after", "circa") else span


def step_view(step: dict[str, Any], rests: set[str]) -> dict[str, Any]:
    return {"text": step.get("text_verbatim"), "date": date_words(step), "uncertain": bool(step.get("uncertain")),
            "used": step["pos"] in rests}


def rests_positions(row: dict[str, Any]) -> set[str]:
    return {pos for _e, _v, pos, _k in (row.get("plug", {}).get("rests_at") or {}).values()}


def painting_doc(records: Records, entity: str) -> dict[str, Any]:
    return records.by_kind[(entity, "museum_painting")][0]


def museum_facts(p: dict[str, Any]) -> list[list[Any]]:
    artists = ", ".join(json_list(p.get("artist_names")))
    facts = [["Museum", p.get("institution")], ["Accession number", p.get("accession_number")], ["Title", p.get("title")],
             ["Artist", artists or None], ["Made", p.get("made_year")], ["Acquired", p.get("acquisition_year")],
             ["Size as stated", p.get("dimensions_verbatim")]]
    return [[k, v] for k, v in facts if v not in (None, "")]


def gap_spans(detail: str) -> list[list[int]]:
    """'12 of the window uncovered, 10 of them unexplained: 1935 to 1945; 1936 to 1940' -> the spans."""
    tail = detail.split(":", 1)[1] if ":" in detail else ""
    return [[int(a), int(b)] for a, b in re.findall(r"(\d{4}) to (\d{4})", tail)]


def spans_words(spans: list[list[int]]) -> str:
    return " and ".join(f"{a} to {b}" for a, b in spans)


def number_finding(row, records: Records, images: Images, check: str) -> dict[str, Any]:
    """A check of a Wikidata item against the cards under its number."""
    entity, version = row["s_entity"], row["s_version"]
    item = records.item(entity, version)
    number, qid = item["number_verbatim"], item["qid"]
    cards = card_cited(records, row)
    title = item.get("title") or qid
    detail = row.get("plug", {}).get("detail") or ""
    if check == "number-object-kind":
        seen = sorted({clean(c.get("classification_verbatim")) or "no classification" for c in cards})
        summary = f"Wikidata calls this a {item.get('object_type')}. The card under {number} is classified {', '.join(seen)}."
        left, right = f"A {item.get('object_type')}", f"Classified {', '.join(seen)}"
    elif check == "number-size":
        first = size_words(json_list(item.get("heights_cm"))[0] if item.get("heights_cm") else None,
                           json_list(item.get("widths_cm"))[0] if item.get("widths_cm") else None) or "a size"
        seen = sorted({s for c in cards if (s := size_words(c.get("height_cm"), c.get("width_cm")))})
        summary = f"Wikidata gives {first}. The check read {' or '.join(seen)} from the machine reading of the card under {number}."
        left, right = first, f"Read as {' or '.join(seen)}"
    else:
        creators = json_list(item.get("creator_name"))
        looked = " or ".join("“" + name + "”" for name in detail.replace("looked for: ", "").split(", "))
        summary = f"Wikidata names {', '.join(creators)}. The check looked for {looked} in the machine reading of the card under {number} and did not find it."
        left, right = ", ".join(creators), f"{looked} not found in the machine reading"
    return {"id": f"{CHECKS[check]['slug']}-{qid}-{slug(number)}", "check": check, "artifact": qid, "title": title,
            "artist": ", ".join(json_list(item.get("creator_name"))) or None, "summary": summary, "note": None,
            "sides": [item_side(item, images, left), cards_side(cards, images, right, number=number)]}


def war_gap_finding(row, records: Records, images: Images) -> dict[str, Any]:
    doc = painting_doc(records, row["s_entity"])
    painting = records.value(doc, "painting")
    spans = gap_spans(row["plug"]["detail"])
    rests = rests_positions(row)
    steps = [step_view(e, rests) for e in events_of(doc)]
    aid = artifact_id_museum(row["s_entity"])
    side = {"label": "Museum history", "ref": painting.get("institution"), "url": None,
            "says": f"No firm date between {spans_words(spans).replace(' to ', ' and ')}", "quotes": [], "facts": museum_facts(painting), "cards": [],
            "images": image_list(images.add(painting.get("image_path"), painting.get("image_licence"), painting.get("institution") or "Museum", painting.get("title") or "")),
            "others": [], "steps": steps}
    return {"id": f"war-gap-{aid}", "check": "war-gap", "artifact": aid, "title": painting.get("title"),
            "artist": ", ".join(json_list(painting.get("artist_names"))) or None,
            "summary": f"The museum's history gives no firm date between {'; or between '.join(f'{a} and {b}' for a, b in spans)}.",
            "note": "The marked steps sit on either side of the break. A buyer or dealer named there may simply have held the work; the check cannot tell.", "sides": [side], "window": {"from": 1933, "to": 1945, "open": spans}}


def image_list(picture: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    return [picture] if picture else []


def artifact_id_museum(entity: str) -> str:
    return slug(entity.removeprefix("museum:"))


def year_span(text: str) -> str:
    """'1947-1947' -> '1947'; '1910-1912' -> '1910 to 1912'; several kept, 'None' dropped."""
    out = []
    for part in text.split("; "):
        years = [y for y in part.split("-") if y and y != "None"]
        out.append(years[0] if len(set(years)) == 1 else " to ".join(years))
    return "; ".join(out)


def amounts(text: str, prefix: str = "") -> str:
    """'7000, 70000' -> '$7,000, $70,000'."""
    return ", ".join(f"{prefix}{float(a):,.0f}" for a in text.split(", "))


def ledger_finding(row, records: Records, images: Images, check: str) -> dict[str, Any]:
    entity = row["s_entity"]
    doc = painting_doc(records, entity)
    painting = records.value(doc, "painting")
    entry = records.value(records.docs[(entity, row["s_version"])], "entry")
    rests = rests_positions(row)
    steps = [step_view(e, rests) for e in events_of(doc) if e["pos"] in rests]
    detail = row["plug"]["detail"]
    aid = artifact_id_museum(entity)
    if check == "ledger-dates":
        museum = year_span(detail.split("; museum ", 1)[1])
        ledger = year_span(detail.split("; museum ", 1)[0].removeprefix("ledger "))
        summary = f"The museum dates this dealer step to {museum}. The ledger entry runs {ledger}."
        left, right = f"Dealer step dated {museum}", f"Entry runs {ledger}"
    else:
        museum = amounts(detail.split(";", 1)[0].removeprefix("museum "), "$")
        ledger = amounts(detail.split("; ledger ", 1)[1])
        summary = f"The museum gives {museum}. The ledger transcription gives {ledger} dollars."
        left, right = museum, f"{ledger} dollars"
    facts = [["Dealer", entry.get("dealer")], ["Entry", entry.get("entry_key")], ["Title in the ledger", entry.get("title")],
             ["The museum cites", entry.get("cited_text")], ["Entered", entry.get("entry_year")], ["Sold", entry.get("sale_year")],
             ["Sale price", " ".join(filter(None, (entry.get("price_amount"), entry.get("price_currency")))) or None],
             ["Purchase price", " ".join(filter(None, (entry.get("purchase_amount"), entry.get("purchase_currency")))) or None]]
    sides = [{"label": "Museum history", "ref": painting.get("institution"), "url": None, "says": left, "quotes": [],
              "facts": museum_facts(painting), "cards": [], "others": [], "steps": steps,
              "images": image_list(images.add(painting.get("image_path"), painting.get("image_licence"), painting.get("institution") or "Museum", painting.get("title") or ""))},
             {"label": "Dealer ledger", "ref": entry.get("dealer"), "url": clean(entry.get("page_image_url")), "url_label": "The ledger page", "says": right,
              "quotes": [], "facts": [[k, v] for k, v in facts if v not in (None, "")], "cards": [], "images": [], "others": []}]
    return {"id": f"{check}-{aid}", "check": check, "artifact": aid, "title": painting.get("title"),
            "artist": ", ".join(json_list(painting.get("artist_names"))) or None, "summary": summary, "note": None, "sides": sides}


def notice_parts(records: Records, entity: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    doc = records.by_kind[(entity, "french_notice")][0]
    notice = records.value(doc, "notice")
    numbers = [v["payload"] for v in doc["values"] if v["key"] != "notice"]
    stated = [records.value(d, "statement") for d in records.by_kind.get((entity, "mnr_statement"), [])]
    return notice, numbers, stated


def number_finding_mnr(row, records: Records, images: Images) -> dict[str, Any]:
    notice, numbers, stated = notice_parts(records, row["s_entity"])
    ref = notice["ref"]
    depot = [n for n in numbers if n.get("names_depot")]
    other = [n for n in numbers if not n.get("names_depot")]
    read = [n["number"] for n in depot]
    said = [s["number_verbatim"] for s in stated]
    notice_cards = [card_view(c, images) for n in read for c in records.cards_of(n)]
    side_a = {"label": "French MNR notice", "ref": notice.get("inventory_number") or ref,
              "url": f"https://www.pop.culture.gouv.fr/notice/mnr/{ref}", "says": f"Munich number {', '.join(read)}",
              "quotes": [{"text": n["sentence_verbatim"], "lang": "fr", "where": n.get("found_in")} for n in depot],
              "facts": [[k, v] for k, v in (("Title", notice.get("title")), ("Artist", notice.get("artist_verbatim")), ("Size as stated", notice.get("dimensions_verbatim"))) if v],
              "cards": notice_cards, "images": [], "others": [],
              "other_numbers": [{"number": n["number"], "sentence": n["sentence_verbatim"], "lang": "fr"} for n in other]}
    for n in read:
        for item in records.wikidata_items_with(n):
            picture = images.add(item.get("image_path"), item.get("image_licence"), "Wikimedia Commons", item.get("title") or item["qid"])
            side_a["others"].append({"label": f"Wikidata item stating {n}", "ref": item["qid"], "url": wikidata_url(item["qid"]), "title": item.get("title"),
                                     "artist": ", ".join(json_list(item.get("creator_name"))) or None, "images": image_list(picture)})
    sides = [side_a]
    for s in stated:
        items = [i for i in records.wikidata_items_with(s["number_verbatim"]) if i["qid"] == s["qid"]]
        cards = [card_view(c, images) for c in records.cards_of(s["number_verbatim"])]
        if items:
            sides.append(item_side(items[0], images, f"Munich number {s['number_verbatim']}", cards=cards))
        else:
            sides.append({"label": "Wikidata", "ref": s["qid"], "url": wikidata_url(s["qid"]), "says": f"Munich number {s['number_verbatim']}",
                          "quotes": [], "facts": [["Item", s["qid"]], ["Munich number stated", s["number_verbatim"]]], "cards": cards, "images": [], "others": []})
    return {"id": f"number-{ref}", "check": "mnr-number-agrees", "artifact": ref, "title": notice.get("title"),
            "artist": clean(notice.get("artist_verbatim")), "note": None,
            "summary": f"The notice reads Munich number {', '.join(read)}. Wikidata states {', '.join(said)} for the same MNR record.",
            "sides": sides, "read": read, "stated": said}


def describe_mnr(finding: dict[str, Any]) -> str:
    """What each record calls the work. It says what each says and does not say which is right."""
    title = finding["title"].splitlines()[0]
    parts = [f"The notice's title is “{title}”."]
    for number, side in ((finding["read"][0], finding["sides"][0]), *zip(finding["stated"], finding["sides"][1:])):
        seen: dict[str, str] = {}
        for card in side["cards"]:
            if card.get("subject"):
                seen.setdefault(re.sub(r"\W+", "", card["subject"]).casefold(), card["subject"])
        subjects = list(seen.values())
        if not subjects:
            parts.append(f"No card with a subject is read under {number}.")
        elif len(subjects) == 1:
            parts.append(f"The card under {number} describes “{subjects[0]}”.")
        else:
            more = f" and {len(subjects) - 2} more" if len(subjects) > 2 else ""
            first = " and ".join("“" + s + "”" for s in subjects[:2])
            parts.append(f"The cards under {number} describe {first}{more}.")
    return " ".join(parts)


def mark_swaps(findings: list[dict[str, Any]]) -> None:
    """Two notices whose numbers are each what the other's Wikidata item states."""
    for a in findings:
        for b in findings:
            if a is not b and set(a["read"]) & set(b["stated"]) and set(b["read"]) & set(a["stated"]):
                a["related"] = [{"finding": b["id"], "text": f"{b['title'].splitlines()[0]} ({b['artifact']})",
                                 "note": "Each of these two notices has the number the other's Wikidata item states."}]


def artifact_of(finding: dict[str, Any], records: Records, row: dict[str, Any], images: Images) -> dict[str, Any]:
    """The first view of an artifact: who it is, and its provenance as the records give it."""
    aid = finding["artifact"]
    entity = row["s_entity"]
    base: dict[str, Any] = {"id": aid, "title": finding["title"], "artist": finding["artist"], "findings": [], "checks": [], "photo_links": []}
    if finding["check"] == "mnr-number-agrees":
        notice, _n, stated = notice_parts(records, entity)
        ref = notice["ref"]
        return {**base, "kind": "French MNR notice", "source": {"name": "French MNR notice", "ref": notice.get("inventory_number") or ref, "url": f"https://www.pop.culture.gouv.fr/notice/mnr/{ref}"},
                "image": None, "facts": finding["sides"][0]["facts"],
                "provenance": {"kind": "text", "label": "The notice's history, in its own words", "lang": "fr", "text": notice.get("provenance_verbatim")},
                "links": [{"label": f"Wikidata item for this MNR record", "ref": s["qid"], "url": wikidata_url(s["qid"])} for s in stated]}
    if finding["check"] in ("war-gap", "ledger-dates", "ledger-price"):
        doc = painting_doc(records, entity)
        p = records.value(doc, "painting")
        return {**base, "kind": "Museum painting", "source": {"name": p.get("institution"), "ref": p.get("accession_number"), "url": None},
                "image": images.add(p.get("image_path"), p.get("image_licence"), p.get("institution") or "Museum", p.get("title") or ""),
                "facts": museum_facts(p), "links": [],
                "provenance": {"kind": "steps", "label": "The museum's ownership history, step by step", "steps": [step_view(e, set()) for e in events_of(doc)]}}
    item = records.item(entity, row["s_version"])
    side = finding["sides"][0]
    ids = json.loads(item.get("other_ids") or "{}") if item.get("other_ids") else {}
    held = bool(item.get("image_path")) and not side["images"]
    return {**base, "kind": "Wikidata item", "source": {"name": "Wikidata", "ref": item["qid"], "url": wikidata_url(item["qid"])},
            "image": side["images"][0] if side["images"] else None, "facts": side["facts"],
            "image_note": LEFT_OUT_IMAGE if held else None,
            "links": [{"label": "Other number", "ref": str(v) if k == "mnr" else f"{k.upper()} {v}", "url": None} for k, v in sorted(ids.items())],
            "provenance": {"kind": "records", "label": "What the wartime records hold under its number", "number": item["number_verbatim"], "cards": []}}


def photo_link_view(doc: dict[str, Any], records: Records, images: Images) -> dict[str, Any]:
    link = records.value(doc, "link")
    if link.get("label") != PHOTO_LINK_LABEL:
        raise SystemExit(f"a photo link without its label: {doc['version']}")
    qid, number = link["qid"], link["number_verbatim"]
    items = [i for i in records.wikidata_items_with(number) if i["qid"] == qid]
    item = items[0] if items else {}
    rights = link.get("image_licence")
    pictures = [p for p in (images.add(link.get("front_path"), rights, "National Archives", f"Munich photo for {number}, front"),
                            images.add(link.get("back_path"), rights, "National Archives", f"Munich photo for {number}, back")) if p]
    return {"id": f"{qid}-{slug(number)}", "qid": qid, "number": number, "url": wikidata_url(qid), "title": item.get("title") or qid,
            "artist": ", ".join(json_list(item.get("creator_name"))) or None, "label": PHOTO_LINK_LABEL,
            "item_image": images.add(item.get("image_path"), item.get("image_licence"), "Wikimedia Commons", item.get("title") or qid),
            "photos": pictures, "artifact": None}


def walk(value: Any) -> Iterator[tuple[str, Any]]:
    if isinstance(value, dict):
        for k, v in value.items():
            yield k, v
            yield from walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from walk(v)


def dicts_in(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
    for child in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from dicts_in(child)


def rights_fault(value: Any) -> Optional[str]:
    """What breaks the image rules anywhere in a value: rights not allowed, or CC BY without its credit."""
    for found in dicts_in(value):
        if "rights" not in found:
            continue
        rights = found["rights"]
        if CC_BY.fullmatch(str(rights)):
            if not (found.get("credit") and found.get("source_url") and found.get("licence_url") and found.get("change")):
                return f"a CC BY image without its credit: {found.get('caption')!r}"
        elif rights not in (*OPEN_RIGHTS.values(), NARA_RIGHTS):
            return f"image rights {rights!r}"
    return None


def check_clean(bundle: dict[str, Any]) -> None:
    """Refuse a file that breaks the rules at the top of this module."""
    for key, _value in walk(bundle):
        if key in FORBIDDEN_KEYS:
            raise SystemExit(f"refused: the key {key} must not reach the page")
    if (fault := rights_fault(bundle)):
        raise SystemExit(f"refused: {fault}")
    for link in bundle["photo_links"]:
        if link["label"] != PHOTO_LINK_LABEL:
            raise SystemExit("refused: a photo link without its label")
        if set(link) != PHOTO_LINK_KEYS:
            raise SystemExit(f"refused: a photo link with other fields: {sorted(set(link) ^ PHOTO_LINK_KEYS)}")
    for finding in bundle["findings"]:
        if not finding["sides"]:
            raise SystemExit(f"refused: finding {finding['id']} has no source")
    if {f["id"] for f in bundle["findings"]} != {i for a in bundle["artifacts"] for i in a["findings"]}:
        raise SystemExit("refused: a finding with no artifact")


def build(rows: list[tuple[str, Any, dict[str, Any]]], versions: list[dict[str, Any]], images: Images, *, generation: str,
          extra_cards: Optional[Path] = None, code: Optional[str] = None) -> dict[str, Any]:
    """The whole file from the findings table's rows (view, subject, finding) and the snapshot's versions."""
    records = Records(versions, extra_cards)
    plain = [(view.split(":")[-1], row) for view, _s, row in rows if view.split(":")[-1] not in NOT_SHOWN]
    checks = tally(plain)
    findings: list[dict[str, Any]] = []
    artifacts: dict[str, dict[str, Any]] = {}
    subjects: dict[str, list[tuple[str, dict[str, Any]]]] = collections.defaultdict(list)
    for check, row in plain:
        subjects[row["s_entity"] + "|" + (row["s_version"] if row["s_entity"].startswith("munich:") else "")].append((check, row))
    for check, row in plain:
        if row.get("outcome") != "finding":
            continue
        if check == "mnr-number-agrees":
            finding = number_finding_mnr(row, records, images)
        elif check in ("number-object-kind", "number-size", "number-artist"):
            finding = number_finding(row, records, images, check)
        elif check == "war-gap":
            finding = war_gap_finding(row, records, images)
        elif check in ("ledger-dates", "ledger-price"):
            finding = ledger_finding(row, records, images, check)
        else:
            raise SystemExit(f"a finding from a check with no view: {check}")
        findings.append(finding)
        artifact = artifacts.get(finding["artifact"])
        if artifact is None:
            artifact = artifacts[finding["artifact"]] = artifact_of(finding, records, row, images)
            key = row["s_entity"] + "|" + (row["s_version"] if row["s_entity"].startswith("munich:") else "")
            if finding["check"] in ("ledger-dates", "ledger-price"):
                key = row["s_entity"] + "|"
            lines = [{"check": c, "outcome": outcome_words(r)[0], "reason": outcome_words(r)[1]} for c, r in subjects[key]]
            artifact["checks"] = [line for i, line in enumerate(lines) if line not in lines[:i]]  # two ledger entries can say the same
            if artifact["provenance"]["kind"] == "records":
                number = artifact["provenance"]["number"]
                shown = records.cards_of(number)
                artifact["provenance"]["cards"] = [card_view(c, images) for c in shown]
                # Listed, not hidden: a sub-number read only from a depot number is too weak for a check, but a reader can weigh it.
                artifact["provenance"]["other_cards"] = [
                    {"number": clean(c.get("card_number_verbatim")), "subject": clean(c.get("subject_verbatim")), "url": f"https://catalog.archives.gov/id/{c['naid']}"}
                    for c in records.all_cards(number) if c not in shown] if "/" in number else []
        artifact["findings"].append(finding["id"])
    # The extra sentence and swaps, once all five are known.
    numbers = [f for f in findings if f["check"] == "mnr-number-agrees"]
    mark_swaps(numbers)
    for f in numbers:
        f["note"] = describe_mnr(f)
    order = {key: i for i, key in enumerate(CHECKS)}
    findings.sort(key=lambda f: (order[f["check"]], f["id"] != "number-MNR00234", f["artifact"]))
    for artifact in artifacts.values():
        artifact["checks"].sort(key=lambda c: order[c["check"]])
        for check in artifact["checks"]:
            if check["outcome"] == "finding":
                check["finding"] = next((f["id"] for f in findings if f["artifact"] == artifact["id"] and f["check"] == check["check"]), None)
    for artifact in artifacts.values():
        for link in artifact["links"]:
            link["artifact"] = link["ref"] if link["ref"] in artifacts else None
    links = [photo_link_view(d, records, images) for d in sorted(records.photo_links, key=lambda d: d["version"])]
    for link in links:
        if link["qid"] in artifacts:
            link["artifact"] = link["qid"]
            artifacts[link["qid"]]["photo_links"].append(link)
    counts = next((v["payload"] for d in versions if d["doc_kind"] == "read_summary" for v in d["values"]), {})
    bundle = {
        "format": FORMAT, "generation": generation, "code": code,
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "lead": LEAD, "hand_read": HAND_READ, "machine_reading": MACHINE_READING, "photo_link_label": PHOTO_LINK_LABEL,
        "records": [{"label": label, "count": counts.get(key, 0)} for label, key in (
            ("Wikidata items stating a Munich number", "stated_number"), ("National Archives cards joined to them", "property_card"),
            ("Museum paintings with an ownership history", "museum_painting"), ("French MNR notices", "french_notice_mnr"),
            ("Dealer ledger entries a museum cites", "ledger_entry"), ("Photo links", "photo_link"))],
        "checks": checks, "findings": findings, "artifacts": sorted(artifacts.values(), key=lambda a: a["title"] or ""),
        "photo_links": links, "images_left_out": dict(images.left_out),
    }
    check_clean(bundle)
    return bundle


def read_rows(dsn: str, store: str) -> list[tuple[str, Any, dict[str, Any]]]:
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute("set default_transaction_read_only=on")
        rows = connection.execute("select view_id, subject, finding from okg.concord_findings where store_id=%s", (store,)).fetchall()
    if not rows:
        raise SystemExit(f"no findings in store {store}")
    return rows


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--generation", required=True, help="The generation these findings came from; recorded in the file.")
    parser.add_argument("--out", required=True, type=Path, help="A new folder for findings.json and images/.")
    parser.add_argument("--store", default=STORE)
    parser.add_argument("--code", help="The deployment commit that ran the checks; recorded in the file.")
    parser.add_argument("--cards", type=Path, help="The run's card list, for numbers only a notice names.")
    args = parser.parse_args(argv)
    if args.out.exists():
        raise SystemExit(f"{args.out} exists; give a new folder")
    root = Path(os.environ["PROVENANCE_DATA_ROOT"])
    snapshot = json.loads(gzip.decompress(Path(os.environ["PROVENANCE_SNAPSHOT"]).read_bytes()))
    rows = read_rows(os.environ["OKG_DSN"], args.store)
    work = args.out.with_name(args.out.name + ".part")
    shutil.rmtree(work, ignore_errors=True)
    (work / "images").mkdir(parents=True)
    bundle = build(rows, snapshot["versions"], Images(root, work), generation=args.generation, extra_cards=args.cards, code=args.code)
    (work / "findings.json").write_text(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(work, args.out)
    size = (args.out / "findings.json").stat().st_size
    print(json.dumps({"findings": len(bundle["findings"]), "artifacts": len(bundle["artifacts"]), "photo_links": len(bundle["photo_links"]),
                      "json_bytes": size, "images": len(list((args.out / "images").iterdir())), "left_out": bundle["images_left_out"],
                      "checks": {c["key"]: c["counts"] for c in bundle["checks"]}}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
