"""Connectors for the Deutsches Historisches Museum (DHM) provenance databases:

* **Sonderauftrag Linz** (`https://www.dhm.de/datenbank/linzdb/`): ``dhm-linz:<id>``
* **Munich Central Collecting Point** (`https://www.dhm.de/datenbank/ccp/`): ``dhm-ccp:<id>``

Reads saved HTML/JSONL exports offline (no network during graph builds) and provides a
polite, rate-limited fetcher for building local snapshots. Every parsed field preserves the
verbatim German/English label value alongside normalized numbers and dimensions, plus the
source URL and reuse notice.
"""
from __future__ import annotations

import collections
import hashlib
import html
import json
import os
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional

try:
    from okg.substrate.library.sources.document_versions import DocumentBlock, DocumentValue, DocumentVersion
except ImportError:  # pragma: no cover - allows standalone HTML parsing in GPU/harvest envs without akmon installed
    DocumentBlock = DocumentValue = DocumentVersion = Any  # type: ignore[assignment,misc]

USER_AGENT = os.environ.get("VERSO_USER_AGENT", "Verso research (https://github.com/mitdbg/verso)")

LINZ_BASE = "https://www.dhm.de/datenbank/linzdb/"
CCP_BASE = "https://www.dhm.de/datenbank/ccp/"

DHM_TERMS = (
    "Deutsches Historisches Museum (DHM) online database. Non-commercial research reference; "
    "verify reuse rights and image licensing with DHM / Bundesarchiv before redistribution."
)

# Label mapping for DHM Linz (German + English variants)
LINZ_LABELS: dict[str, str] = {
    "linz-nr.": "linz_no",
    "linz-nr": "linz_no",
    "linz no.": "linz_no",
    "linz number": "linz_no",
    "mü-nr.": "munich_no",
    "mü-nr": "munich_no",
    "mu-nr.": "munich_no",
    "munich no.": "munich_no",
    "künstler": "artist_verbatim",
    "künstler/in": "artist_verbatim",
    "artist": "artist_verbatim",
    "titel": "title_verbatim",
    "title": "title_verbatim",
    "gattung": "object_type_verbatim",
    "objektart": "object_type_verbatim",
    "object type": "object_type_verbatim",
    "material/technik": "material_verbatim",
    "material": "material_verbatim",
    "maße": "dimensions_verbatim",
    "measurements": "dimensions_verbatim",
    "datierung": "date_created_verbatim",
    "verkäufer": "seller_verbatim",
    "seller": "seller_verbatim",
    "vorbesitzer": "former_owner_verbatim",
    "former owner": "former_owner_verbatim",
    "einlieferer": "consignor_verbatim",
    "erwerbungsdatum": "acquisition_date_verbatim",
    "erwerbungsart": "acquisition_mode_verbatim",
    "kaufpreis": "purchase_price_verbatim",
    "vermittler": "intermediary_verbatim",
    "verbleib": "current_location_verbatim",
    "standort": "current_location_verbatim",
    "provenienz": "provenance_verbatim",
    "bemerkungen": "remarks_verbatim",
}

# Label mapping for DHM Munich CCP database (covers both archive card views and live dhm_ccp.php output)
CCP_LABELS: dict[str, str] = {
    "mü-nr.": "munich_no",
    "mü-nr": "munich_no",
    "mu-nr.": "munich_no",
    "munich no.": "munich_no",
    "münchener nr.": "munich_no",
    "linz-nr.": "linz_no",
    "linz-nr": "linz_no",
    "linz-nr. (laut karte)": "linz_no",
    "linz-nr. (laut db sonderauftrag linz)": "linz_no",
    "aussee-nr.": "aussee_no",
    "err-nr.": "err_no",
    "künstler": "artist_verbatim",
    "künstler (transkript)": "artist_verbatim",
    "artist": "artist_verbatim",
    "titel": "title_verbatim",
    "title": "title_verbatim",
    "objekt": "title_verbatim",
    "gattung": "object_type_verbatim",
    "objektart": "object_type_verbatim",
    "material/technik": "material_verbatim",
    "maße": "dimensions_verbatim",
    "höhe": "height_cm",
    "breite": "width_cm",
    "bergungsort": "depot_verbatim",
    "depot": "depot_verbatim",
    "eingang": "arrival_date_verbatim",
    "eingangsdatum": "arrival_date_verbatim",
    "ausgang": "exit_date_verbatim",
    "ausgangsdatum": "exit_date_verbatim",
    "empfänger": "recipient_verbatim",
    "verbleib": "destination_verbatim",
    "vorbesitzer": "former_owner_verbatim",
    "provenienz": "provenance_verbatim",
    "herkunft/verbleib/sozietät": "provenance_verbatim",
    "einlieferung": "seller_verbatim",
    "restitution": "recipient_verbatim",
    "bemerkungen": "remarks_verbatim",
}

_TR_PAIR = re.compile(r"(?is)<tr[^>]*>\s*<t[hd][^>]*>(.*?)</t[hd]>\s*<td[^>]*>(.*?)</td>\s*</tr>")
_DT_DD = re.compile(r"(?is)<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>")
_DIM_CM = re.compile(r"(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*(cm|mm|m)\b", re.I)
_NORM_NUM = re.compile(r"^0*(\d+(?:[a-zA-Z]|/\d+[a-zA-Z]?)?)")


def _clean_html(raw: str) -> str:
    text = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text)).replace("\xa0", " ")
    return "\n".join(re.sub(r"[ \t\r]+", " ", line).strip() for line in text.split("\n")).strip()


def normalize_number(raw: Any) -> Optional[str]:
    """Normalize a Linz or Munich number (strips leading zeros and surrounding text)."""
    if raw is None:
        return None
    text = re.sub(r"\s+", "", str(raw)).strip()
    m = _NORM_NUM.search(re.sub(r"^(?:M[üu]-?Nr\.?|Linz-?Nr\.?|No\.?)", "", text, flags=re.I))
    return m.group(1) if m else None


def parse_dimensions_cm(text: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Extract (height_cm, width_cm) as decimal strings from a DHM dimensions string."""
    if not text:
        return None, None
    m = _DIM_CM.search(text)
    if not m:
        return None, None
    a = float(m.group(1).replace(",", "."))
    b = float(m.group(2).replace(",", "."))
    unit = m.group(3).lower()
    factor = 0.1 if unit == "mm" else (100.0 if unit == "m" else 1.0)
    return f"{a * factor:g}", f"{b * factor:g}"


def _parse_dhm_html(page: str, label_map: Mapping[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    other: list[list[str]] = []
    pairs = _TR_PAIR.findall(page) or _DT_DD.findall(page)
    for raw_label, raw_val in pairs:
        label = _clean_html(raw_label).strip().rstrip(":").strip()
        value = _clean_html(raw_val)
        if not label or not value:
            continue
        low = label.lower()
        # Skip DHM placeholder text ("Nähere Angaben s. Bild/Scan") so real titles from Restitutionskartei win.
        if low == "objekt" and "nähere angaben" in value.lower():
            other.append([label, value])
            continue
        if low == "datierung":
            if "eingang" in value.lower() or "receipt" in value.lower():
                out.setdefault("arrival_date_verbatim", re.sub(r"\s*\([^)]*\)\s*$", "", value).strip())
                continue
            if "ausgang" in value.lower() or "issue" in value.lower():
                out.setdefault("exit_date_verbatim", re.sub(r"\s*\([^)]*\)\s*$", "", value).strip())
                continue
        mapped = label_map.get(low)
        if mapped and mapped not in out:
            out[mapped] = value.replace(",", ".") if mapped in ("height_cm", "width_cm") else value
        else:
            other.append([label, value])
    if other:
        out["other_fields"] = other
    h_cm, w_cm = parse_dimensions_cm(out.get("dimensions_verbatim"))
    if h_cm and w_cm:
        out["height_cm"] = h_cm
        out["width_cm"] = w_cm
    if out.get("linz_no"):
        out["linz_no_norm"] = normalize_number(out["linz_no"])
    if out.get("munich_no"):
        out["munich_no_norm"] = normalize_number(out["munich_no"])
    return out


def parse_linz_page(page: str, *, record_id: str, url: str = "") -> dict[str, Any]:
    """Parse one DHM Sonderauftrag Linz HTML record page."""
    parsed = _parse_dhm_html(page, LINZ_LABELS)
    return {
        "record_id": record_id,
        "database": "dhm_linz",
        "source_url": url or f"{LINZ_BASE}?{record_id}",
        "terms": DHM_TERMS,
        **parsed,
    }


def parse_ccp_page(page: str, *, record_id: str, url: str = "") -> dict[str, Any]:
    """Parse one DHM Munich Central Collecting Point HTML record page."""
    parsed = _parse_dhm_html(page, CCP_LABELS)
    return {
        "record_id": record_id,
        "database": "dhm_ccp",
        "source_url": url or f"{CCP_BASE}?{record_id}",
        "terms": DHM_TERMS,
        **parsed,
    }


def _decode_dhm_html(raw_bytes: bytes) -> str:
    """Decode DHM HTML without silently corrupting umlauts: try UTF-8, then Windows-1252 / Latin-1."""
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1252", errors="strict")


def load_dhm_jsonl_versions(
    *,
    database: str,
    rows: Iterable[Mapping[str, Any]],
    counts: Optional[collections.Counter] = None,
) -> Iterator[DocumentVersion]:
    """Read pre-parsed DHM Linz/CCP JSONL rows into AKMON DocumentVersions."""
    if database not in ("dhm_linz", "dhm_ccp"):
        raise ValueError(f"unsupported DHM database {database!r}")
    counter = counts if counts is not None else collections.Counter()
    prefix = "dhm-linz" if database == "dhm_linz" else "dhm-ccp"
    value_name = f"{database}_record"
    for row in rows:
        rid = str(row.get("record_id") or row.get("id") or "").strip()
        if not rid:
            continue
        parsed = dict(row)
        parsed.setdefault("database", database)
        parsed.setdefault("terms", DHM_TERMS)
        if parsed.get("linz_no") and not parsed.get("linz_no_norm"):
            parsed["linz_no_norm"] = normalize_number(parsed["linz_no"])
        if parsed.get("munich_no") and not parsed.get("munich_no_norm"):
            parsed["munich_no_norm"] = normalize_number(parsed["munich_no"])
        issued = str(parsed.get("fetched_at") or "2026-01-01T00:00:00Z")
        title = str(parsed.get("title_verbatim") or parsed.get("title") or f"{database} {rid}")
        counter[f"{database}_records"] += 1
        yield DocumentVersion(
            entity=f"{prefix}:{rid}",
            family=database,
            version=hashlib.sha256(json.dumps(parsed, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16],
            issued_at=issued,
            doc_kind=value_name,
            title=title,
            blocks=[],
            values=[DocumentValue(key=f"{prefix}:{rid}", name=value_name, payload=parsed)],
        )


def load_dhm_versions(
    *,
    database: str,
    index_path: Path,
    pages_dir: Path,
    counts: Optional[collections.Counter] = None,
) -> Iterator[DocumentVersion]:
    """Read a fetched DHM snapshot (index.jsonl + raw HTML pages) into AKMON DocumentVersions."""
    if database not in ("dhm_linz", "dhm_ccp"):
        raise ValueError(f"unsupported DHM database {database!r}")
    counter = counts if counts is not None else collections.Counter()
    parser = parse_linz_page if database == "dhm_linz" else parse_ccp_page
    prefix = "dhm-linz" if database == "dhm_linz" else "dhm-ccp"
    value_name = f"{database}_record"

    if not index_path.is_file():
        counter[f"{database}_index_missing"] += 1
        return

    for line in index_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        counter[f"{database}_index_rows"] += 1
        if row.get("status") != 200:
            counter[f"{database}_skipped_status"] += 1
            continue
        rid = str(row["record_id"])
        page_file = pages_dir / f"{rid}.html"
        if not page_file.is_file():
            counter[f"{database}_page_missing"] += 1
            continue
        raw_bytes = page_file.read_bytes()
        digest = hashlib.sha256(raw_bytes).hexdigest()
        if row.get("sha256") and digest != row["sha256"]:
            counter[f"{database}_sha_mismatch"] += 1
            continue
        parsed = parser(_decode_dhm_html(raw_bytes), record_id=rid, url=str(row.get("url") or ""))
        issued = str(row.get("fetched_at") or "").strip()
        if not issued:
            raise ValueError(f"{database} record {rid!r} is missing fetched_at in {index_path}")
        title = parsed.get("title_verbatim") or f"{database} {rid}"
        counter[f"{database}_records"] += 1
        yield DocumentVersion(
            entity=f"{prefix}:{rid}",
            family=database,
            version=digest[:16],
            issued_at=issued,
            doc_kind=value_name,
            title=str(title),
            raw_sha256=digest,
            blocks=(DocumentBlock(key="record", kind="json", text=json.dumps(parsed, sort_keys=True, ensure_ascii=False)),),
            values=(DocumentValue(key="record", name=value_name, payload=parsed),),
        )


def export_ccp_transcripts_for_ocr(records: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Index DHM Munich CCP structured transcripts by normalized Munich number.

    Used to pair NARA M1946 card images with ground-truth DHM transcripts for
    PaddleOCR / VLM benchmarking and fine-tuning.
    """
    out: dict[str, dict[str, Any]] = {}
    for rec in records:
        mu = rec.get("munich_no_norm") or normalize_number(rec.get("munich_no"))
        if not mu:
            continue
        out[mu] = {
            "munich_no": mu,
            "munich_no_verbatim": rec.get("munich_no"),
            "linz_no": rec.get("linz_no_norm") or normalize_number(rec.get("linz_no")),
            "artist": rec.get("artist_verbatim"),
            "title": rec.get("title_verbatim"),
            "object_type": rec.get("object_type_verbatim"),
            "material": rec.get("material_verbatim"),
            "measurements": rec.get("dimensions_verbatim"),
            "depot": rec.get("depot_verbatim"),
            "arrival_date": rec.get("arrival_date_verbatim"),
            "exit_date": rec.get("exit_date_verbatim"),
            "former_owner": rec.get("former_owner_verbatim"),
            "destination": rec.get("destination_verbatim") or rec.get("recipient_verbatim"),
            "source_url": rec.get("source_url"),
        }
    return out


def fetch_dhm_pages(
    urls: Iterable[tuple[str, str]],
    out_dir: Path,
    *,
    delay_s: float = 1.5,
    opener: Optional[Any] = None,
) -> Path:
    """Politely fetch DHM record pages into ``out_dir/raw/<id>.html`` and ``out_dir/index.jsonl``."""
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    index_path = out_dir / "index.jsonl"
    seen: set[str] = set()
    if index_path.is_file():
        for line in index_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                seen.add(str(json.loads(line).get("record_id")))

    open_fn = opener or (lambda req: urllib.request.urlopen(req, timeout=30))
    first = True
    with index_path.open("a", encoding="utf-8") as log:
        for rid, url in urls:
            if str(rid) in seen:
                continue
            if not first and delay_s > 0:
                time.sleep(delay_s)
            first = False
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            now = datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
            try:
                with open_fn(req) as resp:
                    body = resp.read()
                    status = getattr(resp, "status", 200)
                digest = hashlib.sha256(body).hexdigest()
                (raw_dir / f"{rid}.html").write_bytes(body)
                log.write(json.dumps({"record_id": str(rid), "url": url, "status": status, "sha256": digest, "fetched_at": now}) + "\n")
            except Exception as exc:
                log.write(json.dumps({"record_id": str(rid), "url": url, "status": 0, "error": str(exc), "fetched_at": now}) + "\n")
            log.flush()
    return index_path
