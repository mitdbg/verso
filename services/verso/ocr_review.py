"""Human-in-the-loop OCR verification and correction store.

Stores verified or corrected OCR field values in an append-only JSONL log
(``ocr-reviews.jsonl``) inside ``VERSO_NOTES_DIR`` alongside the shortlist.
Exports cleanly as JSONL so researcher corrections directly feed the next
LoRA fine-tuning pass.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import workbench as W

REVIEWS_FILE = "ocr-reviews.jsonl"
VALID_STATUSES = frozenset({"verified", "corrected", "flagged"})
MAX_FIELDS = 40
MAX_FIELD_LEN = 4000
MAX_NOTE_LEN = 2000
MAX_REVIEWS_BYTES = 16_000_000


class OcrReviewError(RuntimeError):
    """Raised when the OCR review log cannot be read or written."""


class OcrReviewStore:
    """Append-only log of researcher OCR verifications and field corrections."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.path = folder / REVIEWS_FILE
        self._lock = threading.RLock()

    def problem(self) -> str | None:
        return None if self.folder.is_dir() else "the folder named for working notes does not exist"

    def _lines(self) -> list[dict[str, Any]]:
        try:
            raw_lines = [line for line in self.path.read_bytes().split(b"\n") if line.strip()]
            out: list[dict[str, Any]] = []
            for i, line in enumerate(raw_lines):
                try:
                    item = json.loads(line.decode("utf-8"))
                except ValueError:
                    if i != len(raw_lines) - 1 and raw_lines[i + 1] != W.CUT_LINE:
                        raise
                    continue
                if item.get("op") != "cut":
                    out.append(item)
            return out
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            raise OcrReviewError(f"the OCR review file could not be read: {type(error).__name__}") from error

    def latest_map(self) -> dict[str, dict[str, Any]]:
        """Replay the log into the latest review state per ``record_id``."""
        state: dict[str, dict[str, Any]] = {}
        for row in self._lines():
            rid = row.get("record_id")
            if isinstance(rid, str) and rid:
                state[rid] = row
        return state

    def get(self, record_id: str) -> dict[str, Any] | None:
        return self.latest_map().get(record_id)

    def listing(self, status: str = "") -> list[dict[str, Any]]:
        items = list(self.latest_map().values())
        if status:
            items = [i for i in items if i.get("status") == status]
        items.sort(key=lambda i: i.get("updated_at", ""), reverse=True)
        return items

    def save(self, data: dict[str, Any], records: W.RecordStore | None = None) -> dict[str, Any]:
        """Validate and append one OCR verification/correction entry."""
        if not isinstance(data, dict):
            raise ValueError("Payload must be a JSON object.")
        record_id = data.get("record_id")
        if not isinstance(record_id, str) or not record_id.strip() or len(record_id) > 200:
            raise ValueError("record_id must be a non-empty string.")
        record_id = record_id.strip()

        if records is not None and not records.titles([record_id]):
            raise ValueError("No record with this identifier exists in the loaded dataset.")

        status = data.get("status", "corrected")
        if status not in VALID_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(sorted(VALID_STATUSES))}.")

        fields = data.get("fields")
        if not isinstance(fields, dict) or len(fields) > MAX_FIELDS:
            raise ValueError(f"fields must be an object with at most {MAX_FIELDS} keys.")
        clean_fields: dict[str, str] = {}
        for k, v in fields.items():
            if not isinstance(k, str) or not k.strip() or len(k) > 100:
                raise ValueError("Each field key must be a short string.")
            val = "" if v is None else str(v)
            if len(val) > MAX_FIELD_LEN:
                raise ValueError(f"Field {k!r} exceeds {MAX_FIELD_LEN} characters.")
            clean_fields[k.strip()] = val.strip()

        note = data.get("note", "")
        if not isinstance(note, str) or len(note) > MAX_NOTE_LEN:
            raise ValueError(f"note must be text of at most {MAX_NOTE_LEN} characters.")

        adapter = str(data.get("adapter") or "").strip()[:120]
        reviewer = str(data.get("reviewer") or "").strip()[:120]
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        entry = {
            "record_id": record_id,
            "status": status,
            "fields": clean_fields,
            "note": note.strip(),
            "adapter": adapter,
            "reviewer": reviewer,
            "updated_at": now,
        }

        with self._lock:
            try:
                if self.path.exists() and self.path.stat().st_size > MAX_REVIEWS_BYTES:
                    raise OcrReviewError("the OCR review file is full")
                encoded = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
                if self.path.exists() and self.path.stat().st_size:
                    with self.path.open("rb") as tail:
                        tail.seek(-1, os.SEEK_END)
                        if tail.read(1) != b"\n":
                            encoded = b"\n" + W.CUT_LINE + b"\n" + encoded
                fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
                try:
                    os.write(fd, encoded)
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError as error:
                raise OcrReviewError(f"the OCR review file could not be written: {type(error).__name__}") from error
        return entry

    def export_jsonl(self) -> str:
        """Render all latest verified/corrected reviews as newline-delimited JSON."""
        rows = [
            r for r in self.listing()
            if r.get("status") in ("verified", "corrected")
        ]
        return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
