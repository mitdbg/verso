"""Connector for the German Lost Art Foundation (Deutsches Zentrum Kulturgutverluste — lostart.de).

Reads saved JSON / JSONL exports of Lost Art search requests (Suchmeldungen) and found-object
reports (Fundmeldungen) offline (no network during graph builds), and provides a polite,
rate-limited fetcher for research snapshots. Every report carries an explicit claim notice:
a Lost Art entry is a reported loss or found-object notice for a researcher to verify, not a
legal determination of ownership.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional

try:
    from okg.substrate.library.sources.document_versions import (
        DocumentBlock,
        DocumentValue,
        DocumentVersion,
    )
except ImportError:  # pragma: no cover - allows standalone HTML parsing without akmon installed
    DocumentBlock = DocumentValue = DocumentVersion = Any  # type: ignore[assignment,misc]

USER_AGENT = os.environ.get("VERSO_USER_AGENT", "Verso research (https://github.com/mitdbg/verso)")
LOSTART_BASE = "https://www.lostart.de"

LOSTART_TERMS = (
    "Deutsches Zentrum Kulturgutverluste (Lost Art Database, lostart.de). "
    "Non-commercial research reference; verify reuse rights with DZK before redistribution."
)
LOSTART_CLAIM_LABEL = (
    "Reported search or found-object notice on lostart.de — a lead for a researcher to read, "
    "not a legal finding of ownership or looting."
)

_CM_PAIR = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:cm)?\s*[×xX]\s*(\d+(?:[.,]\d+)?)\s*(?:cm)?", re.I)
_ARTICLE_RE = re.compile(r"(?is)<article\b[^>]*class=\"[^\"]*teaser[^\"]*\"[^>]*>(.*?)</article>")
_HREF_ID_RE = re.compile(r"href=\"(/de/(verlust|fund)/objekt/[^\"]+/(\d+))\"", re.I)
_H3_TITLE_RE = re.compile(r"(?is)<h3[^>]*>(.*?)</h3>")
_REPORT_TYPE_RE = re.compile(r"(?is)field--name-field-report-type[^>]*>(.*?)</div>")
_INLINE_FIELD_RE = re.compile(
    r"(?is)<div class=\"field__label\"[^>]*>(.*?)</div>\s*<div class=\"field__item\"[^>]*>(.*?)</div>"
)
_STATUS_TAG_RE = re.compile(r"(?is)<div class=\"overlay-tag[^\"]*\"[^>]*>(.*?)</div>")


def _strip_tags(raw: str) -> str:
    import html as _html

    return " ".join(_html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw)).split()).strip()


def parse_lostart_search_html(page: str) -> list[dict[str, Any]]:
    """Parse live ``lostart.de/de/suche`` Drupal search HTML into normalized Lost Art records."""
    out: list[dict[str, Any]] = []
    for art in _ARTICLE_RE.findall(page or ""):
        m_href = _HREF_ID_RE.search(art)
        if not m_href:
            continue
        rel_url, kind_slug, la_id = m_href.group(1), m_href.group(2).lower(), m_href.group(3)
        m_title = _H3_TITLE_RE.search(art)
        m_type = _REPORT_TYPE_RE.search(art)
        m_status = _STATUS_TAG_RE.search(art)

        raw: dict[str, Any] = {
            "lostart_id": la_id,
            "type": _strip_tags(m_type.group(1)) if m_type else ("Fundmeldung" if kind_slug == "fund" else "Suchmeldung"),
            "title": _strip_tags(m_title.group(1)) if m_title else None,
            "source_url": f"{LOSTART_BASE}{rel_url}",
        }
        status_txt = _strip_tags(m_status.group(1)) if m_status else None
        for raw_label, raw_val in _INLINE_FIELD_RE.findall(art):
            label = _strip_tags(raw_label).lower()
            val = _strip_tags(raw_val)
            if not val:
                continue
            if "hersteller" in label or "künstler" in label:
                raw.setdefault("artist", val)
            elif "objektart" in label:
                raw.setdefault("object_type", val)
            elif "datierung" in label:
                raw.setdefault("date_created", val)
            elif "maße" in label:
                raw.setdefault("dimensions", val)
            elif "institution" in label or "meldende" in label:
                raw.setdefault("reporter", val)
            elif "provenienz" in label:
                raw.setdefault("provenance", val)
        rec = parse_lostart_record(raw)
        if rec is not None:
            if status_txt:
                rec["status_tag"] = status_txt
            out.append(rec)
    return out


def parse_lostart_record(raw: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """Normalize one Lost Art JSON record (API hit or scraped object dict) cleanly."""
    la_id = str(raw.get("lostart_id") or raw.get("id") or raw.get("objectId") or "").strip()
    if not la_id:
        return None

    kind_raw = str(raw.get("record_type") or raw.get("type") or raw.get("category") or "search").lower()
    record_type = "found" if ("fund" in kind_raw or "found" in kind_raw) else "search"

    title = str(raw.get("title") or raw.get("titel") or "").strip() or None
    artist = raw.get("artist") or raw.get("hersteller") or raw.get("creator")
    if isinstance(artist, list):
        artist_str = "; ".join(str(a).strip() for a in artist if str(a).strip()) or None
    else:
        artist_str = str(artist).strip() if artist else None

    dims = str(raw.get("dimensions") or raw.get("masse") or raw.get("measurements") or "").strip() or None
    h_cm, w_cm = None, None
    if dims:
        m = _CM_PAIR.search(dims)
        if m:
            h_cm = m.group(1).replace(",", ".")
            w_cm = m.group(2).replace(",", ".")

    prov = raw.get("provenance") or raw.get("provenienz") or raw.get("history")
    prov_str = str(prov).strip() if prov else None
    reporter = str(raw.get("reporter") or raw.get("institution") or raw.get("meldende_stelle") or "").strip() or None
    url = str(raw.get("source_url") or raw.get("url") or f"{LOSTART_BASE}/de/suche/{la_id}").strip()

    return {
        "lostart_id": la_id,
        "record_type": record_type,
        "title_verbatim": title,
        "artist_verbatim": artist_str,
        "object_type_verbatim": str(raw.get("object_type") or raw.get("objektart") or "").strip() or None,
        "material_verbatim": str(raw.get("material") or raw.get("material_technik") or "").strip() or None,
        "dimensions_verbatim": dims,
        "height_cm": h_cm,
        "width_cm": w_cm,
        "date_created_verbatim": str(raw.get("date_created") or raw.get("datierung") or "").strip() or None,
        "provenance_verbatim": prov_str,
        "reporter_verbatim": reporter,
        "munich_no": str(raw.get("munich_no") or raw.get("mu_nr") or "").strip() or None,
        "linz_no": str(raw.get("linz_no") or "").strip() or None,
        "source_url": url,
        "terms_note": LOSTART_TERMS,
        "claim_label": LOSTART_CLAIM_LABEL,
    }


def _version_id(entity: str, family: str, payload: Mapping[str, Any]) -> str:
    body = json.dumps({"entity": entity, "family": family, "payload": payload}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def load_lostart_versions(
    rows: Iterable[Mapping[str, Any]],
    counts: collections.Counter,
    *,
    issued_at: Optional[str] = None,
) -> Iterator[DocumentVersion]:
    """Yield Akmon ``DocumentVersion`` records for Lost Art reports."""
    ts = issued_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen: set[str] = set()
    for raw in rows:
        counts["lostart_de_rows_read"] += 1
        rec = parse_lostart_record(raw)
        if rec is None:
            counts["lostart_de_left_out_no_id"] += 1
            continue
        la_id = rec["lostart_id"]
        if la_id in seen:
            counts["lostart_de_left_out_repeated"] += 1
            continue
        seen.add(la_id)
        counts["lostart_de_record"] += 1
        counts[f"lostart_de_{rec['record_type']}"] += 1

        entity = f"lostart:{la_id}"
        title = rec.get("title_verbatim") or f"Lost Art {la_id}"
        text_lines = [
            f"{k}: {rec[k]}"
            for k in (
                "lostart_id", "record_type", "artist_verbatim", "title_verbatim",
                "object_type_verbatim", "dimensions_verbatim", "provenance_verbatim", "reporter_verbatim",
            )
            if rec.get(k)
        ]
        yield DocumentVersion(
            entity=entity,
            family=f"lostart:{la_id}",
            version=_version_id(entity, f"lostart:{la_id}", rec),
            issued_at=ts,
            doc_kind="lostart_report",
            title=title,
            blocks=[DocumentBlock("report", "text", "\n".join(text_lines), {"source_url": rec["source_url"]})],
            values=[DocumentValue(key="report", name="lostart_report", payload=rec)],
        )


def fetch_lostart_search(
    query: str,
    *,
    max_pages: int = 5,
    pause_s: float = 2.0,
    out_jsonl: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Politely fetch public Lost Art JSON search pages for research snapshots (respecting rate limits)."""
    results: list[dict[str, Any]] = []
    for page in range(1, max_pages + 1):
        params = urllib.parse.urlencode({"q": query, "page": page, "format": "json"})
        url = f"{LOSTART_BASE}/api/v1/search?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        items = payload.get("items") or payload.get("results") or []
        if not items:
            break
        for item in items:
            rec = parse_lostart_record(item)
            if rec is not None:
                results.append(rec)
        if page < max_pages:
            time.sleep(pause_s)
    if out_jsonl is not None:
        out_jsonl.parent.mkdir(parents=True, exist_ok=True)
        out_jsonl.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results),
            encoding="utf-8",
        )
    return results
