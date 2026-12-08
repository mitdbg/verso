"""The registry adapter of the owner index. Runs after the records source and reads its snapshot,
so museums and notices come from one read, and reads the ledgers and cards itself."""
from __future__ import annotations

import collections
import hashlib
import sys
from pathlib import Path
from typing import Any

from okg.substrate.library.sources.base import SourceRun
from okg.substrate.library.sources.content_hash_probe import ContentHashProbe
from okg.substrate.library.sources.document_versions import FORMAT_TEXT_STORE, DocumentVersionFacts

from . import adapters, dealer_names, owner_index, ownership, people_names
from . import records as rec

OWNERS_SOURCE = "system:provenance_owners"
_FILES = (ownership.CARDS, ownership.KNOEDLER, owner_index.GOUPIL)


class ProvenanceOwners:
    """One document version per normalised name."""

    name = OWNERS_SOURCE
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, data_root: Any, snapshot: Any) -> None:
        self.deployment, self.root, self.snapshot = deployment, Path(str(data_root)), Path(str(snapshot))
        self.counts: Any = None
        self.change_probe = ContentHashProbe(
            content_items=self._files, config={"name": self.name, "profile": self.profile},
            emit_targets=[sys.modules[__name__], owner_index, ownership, ownership.ledger, people_names, dealer_names, rec])

    def _files(self) -> list[tuple[str, Path]]:
        found = [(key, self.root / key) for key in _FILES]
        return [("snapshot", self.snapshot), *found] if self.snapshot.exists() else found

    def run(self, run_id: Any, *, mode: str = "cursor", cursor: Any = None,
            since_progress: Any = None, **_: Any) -> SourceRun:
        del run_id, cursor, since_progress
        data = self.snapshot.read_bytes()
        hashes = {"snapshot": hashlib.sha256(data).hexdigest()}
        blobs: dict[str, bytes] = {}
        for key in _FILES:
            blobs[key] = (self.root / key).read_bytes()
            hashes[key] = hashlib.sha256(blobs[key]).hexdigest()

        def lines(key: str) -> Any:
            return rec.json_lines(blobs[key])

        self.counts = collections.Counter()
        helper = DocumentVersionFacts(self.deployment, format_version=FORMAT_TEXT_STORE)
        for version in owner_index.owner_versions(rec.load_snapshot(data), lines, self.counts):
            helper.add(version)
        return adapters._token(SourceRun(facts=list(helper.facts()), completed_scope=True, next_cursor={},
                                         run_mode=mode, record_set=helper.record_set()),
                               self.change_probe, hashes)
