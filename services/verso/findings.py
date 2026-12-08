"""Provenance findings: a read-only folder made by ``deployment/provenance/export_findings.py``.

They are not in the graph Atlas reads: writing them there would cost 0.18 GB per 1,000 rows. So this
is a small store over one folder, named by ``ATLAS_FINDINGS_DIR``, holding ``findings.json`` and
``images/``. With no folder named, the routes answer 404 and Atlas shows no way in.

The file is loaded once, on first use, and never written. A file that cannot be read stops the
request with an error; there is no empty fallback.
"""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FORMAT = 1
#: An image's name in the folder: its content hash. Nothing else is ever opened.
IMAGE_NAME = re.compile(r"^[0-9a-f]{24}\.(jpg|jpeg|png)$")
MEDIA_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}
#: What a list row carries of a finding. The sides stay on the finding's own page.
ROW_KEYS = ("id", "check", "artifact", "title", "artist", "summary")


@dataclass(frozen=True)
class Settings:
    root: Path

    @staticmethod
    def from_env(env: dict[str, str] | None = None) -> "Settings | None":
        src = os.environ if env is None else env
        raw = (src.get("VERSO_DATA_DIR") or src.get("ATLAS_FINDINGS_DIR") or "").strip()
        return Settings(Path(raw)) if raw else None


class FindingsError(RuntimeError):
    """The folder is named but its file cannot be used."""


class UnknownCheck(ValueError):
    """A list asked for a check the file does not hold."""


def is_page(path: str) -> bool:
    """A path of the provenance pages, without its leading slash."""
    return path == "provenance" or path.startswith("provenance/")


def page_shell(html: str) -> str:
    """The built index.html for these pages: its name, an empty root, and the app's own script.

    The inline scripts draw the map's first picture and fetch the graph's first answer, and the
    root holds the map's loading panel; none of them belong here, so a slow load shows a plain page."""
    html = re.sub(r"<script(?![^>]*\bsrc=)[^>]*>.*?</script>", "", html, flags=re.S)
    html = re.sub(r'<div id="root">.*?</div>\s*(?=<(?:!--|script|/body))', '<div id="root"></div>', html, count=1, flags=re.S)
    html = re.sub(r"<title>.*?</title>", "<title>Verso · Art Provenance</title>", html, count=1, flags=re.S)
    html = re.sub(r'<meta name="description"[^>]*>', '<meta name="description" content="What checks found when comparing records of paintings." />', html, count=1)
    html = re.sub(r'<link rel="(?:preconnect|preload)"[^>]*>\s*', "", html)
    theme = "<style>html,body{background:#fdfdfc}@media (prefers-color-scheme:dark){html,body{background:#191a1c}}</style>"
    return html.replace("</head>", theme + "</head>", 1)


def first_image(finding: dict[str, Any]) -> dict[str, Any] | None:
    """The picture of the work itself, for a list row: never a card, and never an image that needs a
    credit, because a list row has no room for one."""
    for side in finding["sides"]:
        for image in side.get("images") or []:
            if "credit" not in image:
                return image
    return None


class FindingsStore:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = threading.Lock()
        self._data: dict[str, Any] | None = None

    def data(self) -> dict[str, Any]:
        with self._lock:
            if self._data is None:
                self._data = self._load()
            return self._data

    def _load(self) -> dict[str, Any]:
        path = self.settings.root / "findings.json"
        try:
            bundle = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise FindingsError(f"the findings file could not be read: {type(error).__name__}") from error
        if not isinstance(bundle, dict) or bundle.get("format") != FORMAT:
            found = bundle.get("format") if isinstance(bundle, dict) else None
            raise FindingsError(f"the findings file has format {found!r}, not {FORMAT}")
        try:
            findings = bundle["findings"]
            by_id = {f["id"]: f for f in findings}
            slugs = {c["slug"]: c["key"] for c in bundle["checks"]}
            rows = []
            for finding in findings:
                row = {k: finding[k] for k in ROW_KEYS}
                row["image"] = first_image(finding)
                rows.append((row, " ".join(str(v) for v in (finding["title"], finding["artist"], finding["summary"], finding["artifact"]) if v).casefold()))
            artifacts = {a["id"]: a for a in bundle["artifacts"]}
            for key in ("generation", "exported_at", "lead", "hand_read", "machine_reading", "photo_link_label", "records", "photo_links"):
                bundle[key]
            checks = {c["key"]: (c["name"], c["caution"], c["decided"], c["asked"]) for c in bundle["checks"]}
            for finding in findings:
                checks[finding["check"]], artifacts[finding["artifact"]]
            for artifact in artifacts.values():
                for line in artifact["checks"]:
                    checks[line["check"]]
                for finding_id in artifact["findings"]:
                    by_id[finding_id]
        except (KeyError, TypeError) as error:
            raise FindingsError(f"the findings file is incomplete: {type(error).__name__} {error}") from error
        return {"bundle": bundle, "by_id": by_id, "rows": rows, "slugs": slugs, "artifacts": artifacts}

    def summary(self) -> dict[str, Any]:
        d = self.data()
        b = d["bundle"]
        head = {k: b[k] for k in ("generation", "exported_at", "lead", "hand_read", "machine_reading", "photo_link_label", "records", "checks")}
        lead = d["by_id"].get("number-MNR00234")
        return {**head, "findings": len(b["findings"]), "artifacts": len(b["artifacts"]), "photo_links": len(b["photo_links"]), "start_with": lead}

    def findings(self, *, check: str, q: str, offset: int, limit: int) -> dict[str, Any]:
        d = self.data()
        wanted = d["slugs"].get(check) if check else None
        if check and wanted is None:
            raise UnknownCheck(check)
        words = q.casefold().split()
        # The words alone, whichever check is chosen: how many findings each check has for them, for the page's tabs.
        matched = [row for row, text in d["rows"] if all(w in text for w in words)]
        by_check: dict[str, int] = {}
        for row in matched:
            by_check[row["check"]] = by_check.get(row["check"], 0) + 1
        found = [row for row in matched if row["check"] == wanted] if wanted else matched
        return {"total": len(found), "offset": offset, "limit": limit, "items": found[offset:offset + limit], "matched": len(matched), "by_check": by_check}

    def finding(self, finding_id: str) -> dict[str, Any] | None:
        d = self.data()
        finding = d["by_id"].get(finding_id)
        if finding is None:
            return None
        return {**finding, "check_info": next(c for c in d["bundle"]["checks"] if c["key"] == finding["check"]),
                "lead": d["bundle"]["lead"], "machine_reading": d["bundle"]["machine_reading"], "generation": d["bundle"]["generation"]}

    def artifact(self, artifact_id: str) -> dict[str, Any] | None:
        d = self.data()
        artifact = d["artifacts"].get(artifact_id)
        if artifact is None:
            return None
        info = {c["key"]: c for c in d["bundle"]["checks"]}
        summaries = {i: d["by_id"][i]["summary"] for i in artifact["findings"]}
        checks = [{**c, "name": info[c["check"]]["name"], "caution": info[c["check"]]["caution"],
                   "decided": info[c["check"]]["decided"], "asked": info[c["check"]]["asked"]} for c in artifact["checks"]]
        return {**artifact, "checks": checks, "finding_summaries": summaries, "lead": d["bundle"]["lead"],
                "machine_reading": d["bundle"]["machine_reading"], "generation": d["bundle"]["generation"],
                "photo_link_label": d["bundle"]["photo_link_label"]}

    def photo_links(self, *, offset: int, limit: int) -> dict[str, Any]:
        links = self.data()["bundle"]["photo_links"]
        return {"total": len(links), "offset": offset, "limit": limit, "items": links[offset:offset + limit],
                "label": self.data()["bundle"]["photo_link_label"]}

    def image(self, name: str) -> tuple[Path, str] | None:
        """The file and its media type, for a name the folder holds. Only a content-hash name is opened."""
        match = IMAGE_NAME.fullmatch(name)
        if match is None:
            return None
        path = self.settings.root / "images" / name
        return (path, MEDIA_TYPES[match.group(1)]) if path.is_file() else None
