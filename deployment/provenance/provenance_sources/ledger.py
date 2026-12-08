"""The reference of a Knoedler stock book entry. No OKG here, because ``export_records.py`` reads it too."""
from __future__ import annotations

from typing import Any, Mapping

KNOEDLER = "laptop/sources-mosaic/out/records/knoedler.jsonl"


def ledger_ref(row: Mapping[str, Any]) -> str:
    """Getty's number, or the row's own key when that number is shared. Getty gives some numbers to
    two different entries, in other books, with other artists and titles. The file marks each with
    ``pi_record_no_repeated`` and gives it a key of the number and a hash, such as
    ``K-1856~3c2008ae``. Both entries are kept, each under its key."""
    attrs = row["attrs"]
    return str(row["key"]) if attrs.get("pi_record_no_repeated") else str(attrs["pi_record_no"])
