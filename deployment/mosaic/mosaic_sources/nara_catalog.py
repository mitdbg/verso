"""Card index for the US National Archives' collecting-point property cards.

Reads NARA catalogue description records (the public bulk export in the
``nara-national-archives-catalog`` S3 bucket, one JSON object per line, record
group 260) and turns each card's file unit into one flat index row:

* the NARA identifier (``naId``) and the series it belongs to;
* the catalogue title, verbatim, split into classification, subject and the
  card-number text;
* the Munich number, the other depot's name and number, parsed from the
  card-number text, each with the rule that produced it;
* the "Associated name" NARA's indexers recorded, verbatim (often the
  artist, sometimes the owner or dealer; it is not treated as the artist);
* the image URLs, in catalogue order (normally front, then back), with the
  microfilm roll and frame;
* NARA's own machine-read text of each image (``extractedText``), kept
  verbatim; it is one of the readers the pilot measures.

Only ``harvest`` touches the network: it streams NARA's public bulk export
of record group 260 (S3 bucket ``nara-national-archives-catalog``, HTTPS, no
account; not the Catalog API) and keeps the lines of the target series. The
rest reads lines it is given.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

CATALOG_RULE = "nara-title-1"


@dataclass(frozen=True)
class Series:
    naid: int
    code: str
    label: str
    microfilm: str
    collecting_point: str


SERIES: dict[int, Series] = {
    s.naid: s
    for s in (
        Series(3725277, "munich_accessions", "Munich CCP property cards: accessions", "M1946", "Munich"),
        Series(3725278, "munich_transfers", "Munich CCP property cards: transfers", "M1946", "Munich"),
        Series(3725279, "munich_linz", "Munich CCP property cards: Linz", "M1946", "Munich"),
        Series(3725276, "munich_restitutions", "Munich CCP property cards: restitutions", "M1946", "Munich"),
        Series(541599, "munich_photos", "Munich CCP photographs", "M1946", "Munich"),
        Series(2431627, "wiesbaden_accessions", "Wiesbaden CCP property cards: accessions", "M1947", "Wiesbaden"),
        Series(1560059, "marburg_1", "Marburg CCP property cards (series 1560059)", "M1948", "Marburg"),
        Series(1560060, "marburg_2", "Marburg CCP property cards (series 1560060)", "M1948", "Marburg"),
        Series(1560057, "err_card_file", "ERR card file", "M1943", "ERR"),
    )
}

# Titles look like "<Classification>: <Subject>, Property Card Number <text>"
# (Munich), "Property Card Mar 719, Paintings, <Subject>" (Marburg),
# "Painting: WIE 3165/53, Portrait" (Wiesbaden) or "Document ID: R 1976" (ERR).
_MUNICH_TITLE = re.compile(r"^(?P<cls>[^:]+?):\s*(?P<subject>.*?),\s*Property Card Number\s*(?P<num>.+?)\s*$", re.S)
_MARBURG_TITLE = re.compile(r"^Property Card (?P<num>Mar\s+[^,]+),\s*(?P<cls>[^,]+),\s*(?P<subject>.*)$", re.S)
_WIESBADEN_TITLE = re.compile(r"^(?P<cls>[^:]+?):\s*(?P<num>WIE\s+[^,]+),\s*(?P<subject>.*)$", re.S | re.I)
_ERR_TITLE = re.compile(r"^Document ID:\s*(?P<num>.+)$", re.S)

# "4345 / Aussee 2994", "26310/Hoglw 1700/5", "41369 Mu Jagdmuseum 56",
# "3129/3/Hohenfurth 709", "5058/B,gaden 20/37".
_MUNICH_NUMBER = re.compile(
    r"^(?P<mun>\d{1,6}(?!\d)(?:\s*-\s*\d{1,6}(?!\d))?(?:\s*/\s*\d{1,3}(?=\s*/\s*[A-Za-z]))?(?:\s*[a-zA-Z](?![a-zA-Z]))?)"
    r"\s*(?:[/\\,]\s*)?(?P<depot>[A-Za-zÀ-ſ][A-Za-zÀ-ſ'.,()\s-]*?)?\s*[\\/]?\s*"
    r"(?P<depot_no>\d[\dA-Za-z/ .+-]*(?:\([^)]*\))?[\dA-Za-z/ .+-]*)?\s*$"
)
_ARTIST = re.compile(r"Associated name:\s*(?P<name>.+?)\.\s*Image provided", re.S)
_ROLL_FRAME = re.compile(r"m(?P<pub>\d{4})-roll-(?P<roll>\d+)-(?P<frame>\d+)\.jpg$", re.I)
_PATH_ROLL = re.compile(r"/(?P<pub>M\d{4})_(?P<roll>\d{4})/images/(?P<frame>\d+)\.jpg$", re.I)


def normalise_classification(text: str) -> str:
    """Lower-case, singular-insensitive key for a classification ("Paintings" -> "painting")."""
    key = re.sub(r"\s+", " ", text.strip().lower())
    key = key.replace("+", "and").replace("&", "and")
    key = re.sub(r"\s*\(.*?\)\s*", " ", key).strip()
    words = [w[:-1] if w.endswith("s") and len(w) > 3 and not w.endswith("ss") else w for w in key.split()]
    return " ".join(words)


def parse_munich_number(text: str) -> dict[str, Any]:
    """Split the card-number text of an M1946 title.

    Returns the verbatim text and, when the shape is recognised, the Munich
    number and the other depot's name and number. An unrecognised shape keeps
    only the verbatim text and says so; nothing is guessed.
    """
    out: dict[str, Any] = {"card_number_verbatim": text, "munich_no": None, "depot_name": None, "depot_no": None}
    body = text.strip()
    # A leading "USFA <n>" (US Forces Austria number) or "Mar <n>" (Marburg
    # number) is another collecting point's number, not a Munich number.
    other = re.match(r"^(?P<k>USFA|Mar)\.?\s*(?P<n>\d[\d/]*\w?)\s*/?\s*", body)
    if other:
        out["other_no"] = f"{other.group('k')} {other.group('n')}"
        rest = body[other.end():]
        dm = re.match(r"^(?P<depot>[A-Za-zÀ-ſ][A-Za-zÀ-ſ'.,()\s-]*?)\s*(?P<depot_no>\d[\dA-Za-z/ .-]*)?\s*$", rest)
        if dm:
            out["depot_name"] = dm.group("depot").strip(" ,./-") or None
            out["depot_no"] = (dm.group("depot_no") or "").strip() or None
        out["card_number_rule"] = "munich-number-1:other-collecting-point"
        return out
    body = re.sub(r"^(?:Mü|Mu|Mun)\.?\s*(?=\d)", "", body)
    m = _MUNICH_NUMBER.match(body)
    if not m or not m.group("mun"):
        out["card_number_rule"] = "munich-number-1:unparsed"
        return out
    out["munich_no"] = re.sub(r"\s+", "", m.group("mun"))
    depot = (m.group("depot") or "").strip(" ,./-")
    out["depot_name"] = depot or None
    depot_no = (m.group("depot_no") or "").strip()
    out["depot_no"] = depot_no or None
    if out["depot_name"] is None and out["depot_no"] is not None:
        # "45933/2 f - k": no depot named, so the trailing part is a sub-number.
        out["munich_sub"] = out.pop("depot_no")
        out["depot_no"] = None
    out["card_number_rule"] = "munich-number-1"
    return out


def parse_title(title: str, series_code: str) -> dict[str, Any]:
    """Split a catalogue title into classification, subject and number fields."""
    row: dict[str, Any] = {
        "title_verbatim": title,
        "classification_verbatim": None,
        "classification_key": None,
        "subject_verbatim": None,
        "card_number_verbatim": None,
        "munich_no": None,
        "depot_name": None,
        "depot_no": None,
        "other_no": None,
        "title_rule": CATALOG_RULE,
    }
    m = None
    if series_code == "munich_photos":
        # "Photographs: Reference Number(s) 260-MP-4235/18HH,260-MP-..."; kept as
        # photo references; whether they equal Munich numbers is not assumed here.
        refs = re.findall(r"260-MP-([\w/]+)", title)
        if title.startswith("Photographs:") and refs:
            row["classification_verbatim"] = "Photographs"
            row["classification_key"] = "photograph"
            row["card_number_verbatim"] = title.split(":", 1)[1].strip()
            row["other_no"] = ",".join("260-MP-" + r for r in refs)
            row["photo_refs"] = refs
            return row
        row["title_rule"] = CATALOG_RULE + ":unparsed"
        return row
    if series_code.startswith("munich_"):
        m = _MUNICH_TITLE.match(title)
        if m:
            row.update(parse_munich_number(m.group("num")))
    elif series_code.startswith("marburg"):
        m = _MARBURG_TITLE.match(title)
        if m:
            row["card_number_verbatim"] = m.group("num")
            row["other_no"] = re.sub(r"\s+", " ", m.group("num")).strip()
    elif series_code.startswith("wiesbaden"):
        m = _WIESBADEN_TITLE.match(title)
        if m:
            row["card_number_verbatim"] = m.group("num")
            row["other_no"] = re.sub(r"\s+", " ", m.group("num")).strip().upper()
    elif series_code == "err_card_file":
        m = _ERR_TITLE.match(title)
        if m:
            row["card_number_verbatim"] = m.group("num")
            row["other_no"] = m.group("num").strip()
    if m is None:
        row["title_rule"] = CATALOG_RULE + ":unparsed"
        return row
    if "cls" in m.groupdict():
        row["classification_verbatim"] = m.group("cls").strip()
        row["classification_key"] = normalise_classification(m.group("cls"))
        row["subject_verbatim"] = m.group("subject").strip()
    return row


_S3_PREFIX = "https://s3.amazonaws.com/NARAprodstorage/lz/"
_PUBLIC_PREFIX = "https://catalog.archives.gov/medialz/"


def public_image_url(url: str) -> str | None:
    """The catalogue's public address for an image (rule ``nara-media-url-1``).

    The bulk export names NARA's storage bucket, which refuses anonymous reads
    (HTTP 403, checked 2026-10-13); the catalogue serves the same path under
    ``/medialz/``. Any other address is returned unchanged.
    """
    if not url:
        return None
    if url.startswith(_S3_PREFIX):
        return _PUBLIC_PREFIX + url[len(_S3_PREFIX):]
    return url


def roll_frame(filename: str, url: str) -> tuple[str | None, int | None, int | None]:
    m = _ROLL_FRAME.search(filename or "")
    if m:
        return "M" + m.group("pub"), int(m.group("roll")), int(m.group("frame"))
    m = _PATH_ROLL.search(url or "")
    if m:
        return m.group("pub").upper(), int(m.group("roll")), int(m.group("frame"))
    return None, None, None


def series_of(record: dict[str, Any]) -> Series | None:
    for a in record.get("ancestors", []):
        s = SERIES.get(a.get("naId"))
        if s is not None:
            return s
    return None


def card_row(record: dict[str, Any]) -> dict[str, Any] | None:
    """One index row for a file-unit record of a target series, else None."""
    if record.get("levelOfDescription") != "fileUnit":
        return None
    series = series_of(record)
    if series is None:
        return None
    title = record.get("title") or ""
    row: dict[str, Any] = {"naid": record["naId"], "series_naid": series.naid, "series": series.code, "microfilm": series.microfilm}
    row.update(parse_title(title, series.code))
    images = []
    artist = None
    for obj in record.get("digitalObjects", []) or []:
        url = obj.get("objectUrl") or ""
        pub, roll, frame = roll_frame(obj.get("objectFilename") or "", url)
        m = _ARTIST.search(obj.get("objectDescription") or "")
        if m and artist is None:
            artist = m.group("name").strip()
        images.append(
            {
                "object_id": obj.get("objectId"),
                "filename": obj.get("objectFilename"),
                "url": url,
                "download_url": public_image_url(url),
                "bytes": obj.get("objectFileSize"),
                "publication": pub,
                "roll": roll,
                "frame": frame,
                "extracted_text": obj.get("extractedText"),
            }
        )
    row["associated_name_verbatim"] = artist
    row["images"] = images
    row["roll"] = next((i["roll"] for i in images if i["roll"] is not None), None)
    return row


def iter_cards(lines: Iterable[str | bytes]) -> Iterator[dict[str, Any]]:
    for line in lines:
        if not line.strip():
            continue
        row = card_row(json.loads(line)["record"])
        if row is not None:
            yield row


# --------------------------------------------------------------------------
# Harvest: stream the bulk export, keep the target series

BUCKET = "https://nara-national-archives-catalog.s3.amazonaws.com/"
RG260_PREFIX = "descriptions/record-groups/rg_260/"
USER_AGENT = os.environ.get("VERSO_USER_AGENT", "Verso research (https://github.com/mitdbg/verso)")
_NEEDLES = [b'"naId":%d' % n for n in SERIES]

Opener = Callable[[str], Any]


def _open(url: str) -> Any:
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=120)


def list_rg260(opener: Opener = _open) -> list[dict[str, Any]]:
    """Keys, sizes and ETags of the RG 260 files (one S3 listing page holds all 400)."""
    with opener(BUCKET + "?list-type=2&prefix=" + RG260_PREFIX) as resp:
        body = resp.read().decode()
    if "<IsTruncated>true</IsTruncated>" in body:
        raise RuntimeError("S3 listing is truncated; paging is not implemented and files would be missed")
    rows = re.findall(r"<Key>([^<]+)</Key><LastModified>([^<]+)</LastModified><ETag>([^<]+)</ETag>.*?<Size>(\d+)</Size>",
                      body)
    return [{"key": k, "last_modified": m, "etag": e.replace("&quot;", ""), "size": int(z)} for k, m, e, z in rows]


def keep_line(line: bytes) -> bool:
    """True for a record of a target series (cheap byte test, then a parse)."""
    if not any(nd in line for nd in _NEEDLES):
        return False
    rec = json.loads(line)["record"]
    return bool({a.get("naId") for a in rec.get("ancestors", [])} & set(SERIES)) or rec.get("naId") in SERIES


def harvest(out_dir: Path, *, opener: Opener = _open, pause_s: float = 0.5,
            sleep: Callable[[float], None] = time.sleep) -> dict[str, int]:
    """Stream every RG 260 file once and keep only target-series lines.

    Resumable: a file is written to ``.part``, renamed when complete and only
    then listed in ``done.txt``; ``file_log.jsonl`` records each source file's
    size, line count, kept count and SHA-256 of the full stream.
    """
    by_file = out_dir / "by_file"
    by_file.mkdir(parents=True, exist_ok=True)
    done_path = out_dir / "done.txt"
    done = set(done_path.read_text().split()) if done_path.exists() else set()
    listing = list_rg260(opener)
    (out_dir / "bucket_listing.json").write_text(json.dumps(listing, indent=0))
    counts = {"files": len(listing), "skipped": 0, "streamed": 0, "lines": 0, "kept": 0}
    for row in listing:
        name = row["key"].rsplit("/", 1)[1]
        if name in done:
            counts["skipped"] += 1
            continue
        tmp = by_file / (name + ".part")
        h = hashlib.sha256()
        n_lines = n_keep = 0
        with opener(BUCKET + row["key"]) as resp, tmp.open("wb") as out:
            for line in resp:
                h.update(line)
                n_lines += 1
                if keep_line(line):
                    out.write(line if line.endswith(b"\n") else line + b"\n")
                    n_keep += 1
        os.replace(tmp, by_file / name)
        with (out_dir / "file_log.jsonl").open("a") as f:
            f.write(json.dumps({"key": row["key"], "size": row["size"], "sha256": h.hexdigest(),
                                "lines": n_lines, "kept": n_keep}) + "\n")
        with done_path.open("a") as f:
            f.write(name + "\n")
        counts["streamed"] += 1
        counts["lines"] += n_lines
        counts["kept"] += n_keep
        sleep(pause_s)
    return counts
