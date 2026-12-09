"""The three registry adapters. Each runs complete-set through the source runner and reports the
exact token of the bytes it read, so an unchanged input skips a run. The records source reads the
files, once, and writes a snapshot; the items source reads only that snapshot, so versions and
items come from one read, file existence included. Files are read when a source runs."""
from __future__ import annotations

import dataclasses
import hashlib
import os
import sys
from pathlib import Path
from typing import Any

import yaml

from provenance_packs import ItemFacts, ItemSource, PackSource, extract, parse_pack  # noqa: F401
from provenance_packs.compile import ConcordGeneralCompiler
from okg.substrate.library.sources.base import SourceRun
from okg.substrate.library.sources.content_hash_probe import ContentHashProbe
from okg.substrate.library.sources.document_versions import DocumentVersionFacts

from . import records as rec

RECORDS_SOURCE = "system:provenance_records"


def parse_pack_bytes(data: bytes) -> Any:
    return parse_pack(yaml.safe_load(data.decode("utf-8")))


def load_pack(pack_path: Any) -> Any:
    return parse_pack_bytes(Path(str(pack_path)).read_bytes())


def concord_options(deployment_dir: Path) -> dict[str, Any]:
    raw = yaml.safe_load((deployment_dir / "deployment.yaml").read_text(encoding="utf-8"))
    if "concord" in raw:
        return dict(raw["concord"]["options"])
    return dict(raw["modules_config"]["wartime_provenance"]["options"])


def _token(run: SourceRun, probe: ContentHashProbe, hashes: dict[str, str]) -> SourceRun:
    """`run` with the token of the bytes it read; the runner checks it after the run."""
    return dataclasses.replace(run, applied_raw_token=probe.token_from_item_hashes(hashes),
                               applied_token_scope="global", applied_token_authority="exact")


def _probe(adapter: Any, files: Any, config: dict[str, Any]) -> ContentHashProbe:
    return ContentHashProbe(content_items=files,
                            config={"name": adapter.name, "profile": adapter.profile, **config},
                            emit_targets=[sys.modules[__name__], rec, rec.pop_notices, rec.museum_records,
                                          rec.ownership, rec.ownership.ledger, rec.dealer_names, rec.rbs_entries,
                                          rec.dutch_portal, rec.loss_match, rec.sale_records, rec.document_sources])


class IndexedItemFacts(ItemFacts):
    """ItemFacts with its family lookup indexed. The base class scans every version for each
    item, which takes hours at this deployment's scale; the result is the same."""

    def _family_order(self, entity: str, family: str) -> list[Any]:
        index = self.__dict__.get("_order")
        if index is None:
            index = {}
            for ref in self.versions.values():
                index.setdefault((ref.entity, ref.family), []).append(ref)
            for refs in index.values():
                refs.sort(key=lambda v: (v.issued_at, v.version))
            self._order = index
        return index[(entity, family)]


class ProvenanceRecords:
    """The document versions."""

    name = RECORDS_SOURCE
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, data_root: Any, creator_labels: Any, size_units: Any,
                 snapshot: Any, promote_open_museums: bool | None = None,
                 promote_rulings: bool | None = None) -> None:
        self.deployment, self.paths = deployment, (data_root, creator_labels, size_units)
        self.snapshot = snapshot
        env_promote = os.environ.get("VERSO_PROMOTE_ALL") == "1"
        self.promote_open_museums = env_promote if promote_open_museums is None else promote_open_museums
        self.promote_rulings = env_promote if promote_rulings is None else promote_rulings
        self.counts: Any = None
        self.change_probe = _probe(
            self,
            self._files,
            {
                "data_root": str(data_root),
                "promote_open_museums": self.promote_open_museums,
                "promote_rulings": self.promote_rulings,
            },
        )

    def _files(self) -> list[tuple[str, Path]]:
        root, labels, units = self.paths
        return rec.Sources(Path(str(root)), Path(str(labels)), Path(str(units))).files()

    def run(self, run_id: Any, *, mode: str = "cursor", cursor: Any = None,
            since_progress: Any = None, **_: Any) -> SourceRun:
        del run_id, cursor, since_progress
        reading = rec.read_all(
            *self.paths,
            promote_open_museums=self.promote_open_museums,
            promote_rulings=self.promote_rulings,
        )
        self.counts = reading.counts
        rec.save_snapshot(reading, self.snapshot)
        helper = DocumentVersionFacts(self.deployment)
        for version in reading.versions:
            helper.add(version)
        return _token(SourceRun(facts=list(helper.facts()), completed_scope=True, next_cursor={},
                                run_mode=mode, record_set=helper.record_set()),
                      self.change_probe, reading.hashes)


class ProvenancePack(PackSource):
    """The pack, validated by the deployment's own compiler before it is written."""

    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, pack_path: Any) -> None:
        self.pack_path = Path(str(pack_path))
        self.pack_bytes = self.pack_path.read_bytes()
        options = concord_options(self.pack_path.resolve().parents[1])
        super().__init__(deployment, parse_pack_bytes(self.pack_bytes),
                         compiler=ConcordGeneralCompiler(options=options))
        self.change_probe = _probe(self, self._files, {"pack": self.pack_path.name})

    def _files(self) -> list[tuple[str, Path]]:
        return [("pack", self.pack_path)]

    def run(self, run_id: Any, *, mode: str = "cursor", cursor: Any = None,
            since_progress: Any = None, **kw: Any) -> SourceRun:
        out = super().run(run_id, mode=mode, cursor=cursor, since_progress=since_progress, **kw)
        return _token(out, self.change_probe, {"pack": hashlib.sha256(self.pack_bytes).hexdigest()})


class ProvenanceItems:
    """The pack's items, extracted from the snapshot the records source wrote."""

    profile = ItemSource.profile
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, snapshot: Any, pack_path: Any) -> None:
        self.deployment, self.snapshot = deployment, Path(str(snapshot))
        self.pack_path = Path(str(pack_path))
        self.pack_bytes = self.pack_path.read_bytes()
        self.pack = parse_pack_bytes(self.pack_bytes)
        self.name = f"system:concord_items_{self.pack.name}"
        self.change_probe = _probe(self, self._files, {"snapshot": self.snapshot.name})

    def _files(self) -> list[tuple[str, Path]]:
        found = [("pack", self.pack_path)]
        return [("snapshot", self.snapshot), *found] if self.snapshot.exists() else found

    def run(self, run_id: Any, *, mode: str = "cursor", cursor: Any = None,
            since_progress: Any = None, **kw: Any) -> SourceRun:
        del run_id, cursor, since_progress, kw
        data = self.snapshot.read_bytes()
        found = extract(self.pack, rec.load_snapshot(data), {})
        helper = IndexedItemFacts(self.deployment, self.pack, found.items, found.versions)
        hashes = {"snapshot": hashlib.sha256(data).hexdigest(),
                  "pack": hashlib.sha256(self.pack_bytes).hexdigest()}
        return _token(SourceRun(facts=list(helper.facts()), completed_scope=True, next_cursor={},
                                run_mode=mode, record_set=helper.record_set()),
                      self.change_probe, hashes)
