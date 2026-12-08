"""The registry adapter of the Wikidata painting lists, the Commons licence files, Goupil's stock books
and the ERR cards and albums: its own source, apart from the records source and its snapshot, so the
records, the items, the owner index and loss matching read nothing of it.

A run reads its files in a fixed order and returns its facts as a stream: each version is made into
its facts and handed to the runner before the next is made. Nothing holds the set of versions. What
stays in memory is what a join needs: wd_meta's fields by item until the painting list is read, the
filtered image list by file until the licence file is read, and wikidata_rows by item. The runner
takes deletion authority from the completed stream (``missing_from_completed_scope``), so no record
set is built here.

The token must be on the run before its facts are read, so each file is hashed first, in pieces; the
read then hashes the same bytes again as they pass, and a file whose bytes differ stops the run. The
ERR pages are not hashed into the token one by one: the fetch index is, and a page is read only when
its SHA-256 equals the index's. The last version of the stream is the read summary,
``wikidata_read_counts``: every row of every file, used or left out by a named reason.
"""
from __future__ import annotations

import collections
import gzip
import hashlib
import io
import json
import os
import sys
from pathlib import Path
from typing import Any, Iterator, Mapping, Optional, Union

from okg.substrate.library.sources.base import EdgeFact, NodeFact, SourceRun
from okg.substrate.library.sources.content_hash_probe import ContentHashProbe
from okg.substrate.library.sources.document_versions import (
    FORMAT_TEXT_STORE,
    DocumentBlock,
    DocumentValue,
    DocumentVersion,
    DocumentVersionFacts,
)

from . import adapters, err_records as E, wikidata_sources as W
from . import records as rec

WIKIDATA_SOURCE = "system:provenance_wikidata"
SUMMARY_ENTITY = "provenance-wikidata:read"
#: The Commons image lists, read only for the path of each reduced copy.
COMMONS_MANIFESTS = ("manifests/commons.jsonl", "manifests/commons_linz.jsonl")
#: Every file a run reads, in the order it reads them.
FILES = (W.WD_META, *W.WD_LIST, W.WD_FILTER, W.WD_FILTER_LICENCES, W.WD_RESTRICTED, rec.WIKIDATA_ROWS,
         *COMMONS_MANIFESTS, *(k for k, _ in W.COMMONS_FILES), W.GOUPIL, E.INDEX, *E.ALBUM_FILES)
#: What each source's documents are, for a reader of the graph.
ENTITY_PREFIXES = ("wikidata-item:", "commons-file:", "goupil:", "err-card:", "nara-err-album:", "provenance-wikidata:")
_PIECE = 1 << 20


class _Hashing(io.RawIOBase):
    """A file read through a digest, so the bytes parsed are the bytes hashed."""

    def __init__(self, path: Path, digest: Any) -> None:
        self._handle, self._digest = path.open("rb"), digest

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        n = self._handle.readinto(buffer)
        if n:
            self._digest.update(memoryview(buffer)[:n])
        return n or 0

    def close(self) -> None:
        self._handle.close()
        super().close()


def files(root: Path) -> list[tuple[str, Path]]:
    return [(key, root / key) for key in FILES]


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_PIECE):
            digest.update(chunk)
    return digest.hexdigest()


class Reader:
    """The files of one run, each checked against the hash taken before the run."""

    def __init__(self, root: Path, hashes: Mapping[str, str]) -> None:
        self.root, self.hashes, self.checked = root, hashes, set()

    def rows(self, key: str) -> Iterator[Mapping[str, Any]]:
        """The JSON rows of a file, read once in pieces; the hash is checked when the file ends."""
        digest = hashlib.sha256()
        with io.BufferedReader(_Hashing(self.root / key, digest), _PIECE) as raw:
            stream = gzip.GzipFile(fileobj=raw) if key.endswith(".gz") else raw
            for line in stream:
                if line.strip():
                    yield json.loads(line)
            while raw.read(_PIECE):  # a gzip member's tail, so every byte is hashed
                pass
        self._check(key, digest.hexdigest())

    def raw(self, key: str) -> bytes:
        data = (self.root / key).read_bytes()
        self._check(key, hashlib.sha256(data).hexdigest())
        return data

    def _check(self, key: str, found: str) -> None:
        if found != self.hashes[key]:
            raise W.WikidataSourcesError(f"{key} changed while it was read")
        self.checked.add(key)


def records(root: Path, hashes: Mapping[str, str], counts: collections.Counter) -> Iterator[W.Out]:
    """Every record, file by file, as (entity, family, issued, title, kind, payload)."""
    read = Reader(root, hashes)
    images = root / "images"
    meta = W.wikidata_meta(read.rows(W.WD_META), counts)
    yield from W.painting_list(((key, read.rows(key)) for key in W.WD_LIST), meta, counts)
    del meta
    yield from W.filter_images(read.rows(W.WD_FILTER), read.rows(W.WD_FILTER_LICENCES), images, counts)
    yield from W.registry_ids(read.rows(W.WD_RESTRICTED), counts)
    yield from W.items_without_number(read.rows(rec.WIKIDATA_ROWS), counts)
    paths: dict[str, str] = {}
    for key in COMMONS_MANIFESTS:
        for row in read.rows(key):
            counts["commons_manifest_rows_read"] += 1
            paths[str(row["id"]).removeprefix("commons:")] = str(row["out"])

    def held(file: str) -> Optional[str]:
        path = paths.get(file)
        return path if path and os.path.exists(images / path) else None

    for key, family in W.COMMONS_FILES:
        yield from W.commons_licences(key, family, read.rows(key), held, counts)
    del paths
    yield from W.goupil_entries(read.rows(W.GOUPIL), counts)
    yield from E.card_versions(E.index_rows(read.raw(E.INDEX), counts), root / E.PAGES, counts)
    yield from E.album_versions(((key, read.rows(key)) for key in E.ALBUM_FILES), counts)
    if read.checked != set(FILES):
        raise W.WikidataSourcesError(f"files not read to their end: {sorted(set(FILES) - read.checked)}")


def versions(root: Path, hashes: Mapping[str, str], counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per record, then the read summary."""
    for entity, family, issued, title, kind, payload in records(root, hashes, counts):
        yield rec._version(entity, family, issued, title, kind, [("record", kind, payload)])
    summary = {k: counts[k] for k in sorted(counts)}
    yield DocumentVersion(entity=SUMMARY_ENTITY, family="read_summary", version="read_summary", issued_at=W.WD_ISSUED,
                          doc_kind="wikidata_read_summary", title="Wikidata, Commons, Goupil and ERR records read and left out",
                          blocks=[DocumentBlock("counts", "counts", json.dumps(summary, sort_keys=True), {})],
                          values=[DocumentValue(key="counts", name="wikidata_read_counts", payload=summary)])


def facts(deployment: str, stream: Iterator[DocumentVersion]) -> Iterator[Union[NodeFact, EdgeFact]]:
    """The facts of each version as it comes. Every (entity, family) has one version, so a version's
    facts do not depend on any other: the same as one helper holding them all, which a test checks."""
    for version in stream:
        helper = DocumentVersionFacts(deployment, format_version=FORMAT_TEXT_STORE)
        helper.add(version)
        yield from helper.facts()


class ProvenanceWikidata:
    """One document version per record of this source's files, streamed."""

    name = WIKIDATA_SOURCE
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, data_root: Any) -> None:
        self.deployment, self.root = deployment, Path(str(data_root))
        self.counts: collections.Counter = collections.Counter()
        self.change_probe = ContentHashProbe(
            content_items=self._files, config={"name": self.name, "profile": self.profile, "data_root": str(data_root)},
            emit_targets=[sys.modules[__name__], W, E])

    def _files(self) -> list[tuple[str, Path]]:
        return files(self.root)

    def run(self, run_id: Any, *, mode: str = "cursor", cursor: Any = None,
            since_progress: Any = None, **_: Any) -> SourceRun:
        del run_id, cursor, since_progress
        hashes = {key: file_hash(path) for key, path in self._files()}
        self.counts = collections.Counter()
        return adapters._token(SourceRun(facts=facts(self.deployment, versions(self.root, hashes, self.counts)),
                                         completed_scope=True, next_cursor={}, run_mode=mode, record_set=None),
                               self.change_probe, hashes)
