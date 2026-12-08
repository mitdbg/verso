"""The museums source: the museums' open data as its own registry source, apart from the records
source and its snapshot, so the records run and the snapshot are unchanged.

The source is read in pages: at most ``PAGE`` versions at a time are made into facts and handed to the
source runner, which writes them in chunks as it walks the stream, so a run holds one page and not
the whole source. The run still walks the whole scope in one call and says so (``completed_scope``
true): the provision command runs each source once, and the runner refuses a full-scope run of a
discovery source that leaves work for a later call (OKG ``substrate/ingest/runner.py``, the
``discovery crawl forced-full run lacks complete deletion authority`` refusal, and the
``backlogged source run lacks durable identity authority`` refusal for a first run). Deletion comes
from the stream: the registry declares ``missing_from_completed_scope``.

Every file is hashed before any record is read, and again as it is read; a file whose bytes change in
between stops the run. So the token the run reports names exactly the bytes its facts came from.
"""
from __future__ import annotations

import collections
import gzip
import json
import hashlib
import sys
from pathlib import Path
from typing import Any, Iterable, Iterator

from okg.substrate.library.sources.base import SourceRun
from okg.substrate.library.sources.content_hash_probe import ContentHashProbe
from okg.substrate.library.sources.document_versions import FORMAT_TEXT_STORE, DocumentBlock, DocumentValue, DocumentVersion, DocumentVersionFacts

from . import museum_open_data as m

MUSEUMS_SOURCE = "system:provenance_museums"
#: The run's counts, published as a version of their own after the last record, under names nothing else reads.
SUMMARY_ENTITY = "provenance:museums-read"
SUMMARY_KIND = "museums_read_summary"
SUMMARY_VALUE = "museums_read_counts"
#: Versions made into facts at a time.
PAGE = 5000


class MuseumFiles:
    """The museum files, each read once, with the SHA-256 of the bytes read checked against the one
    taken when the run began."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.listed = dict(m.files(root))
        self.expected: dict[str, str] = {}
        self.hashes: dict[str, str] = {}

    def seal(self) -> dict[str, str]:
        """The hash of every file, before anything is read."""
        for key, path in self.listed.items():
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                while chunk := handle.read(1 << 20):
                    digest.update(chunk)
            self.expected[key] = digest.hexdigest()
        return dict(self.expected)

    def _done(self, key: str, digest: str) -> None:
        if self.expected and self.expected.get(key) != digest:
            raise m.MuseumDataError(f"{key} changed while the run read it")
        self.hashes[key] = digest

    def stream(self, key: str) -> Iterator[bytes]:
        digest = hashlib.sha256()
        with self.listed[key].open("rb") as handle:
            while chunk := handle.read(1 << 20):
                digest.update(chunk)
                yield chunk
        self._done(key, digest.hexdigest())

    def raw(self, key: str) -> bytes:
        return b"".join(self.stream(key))

    def check_all_read(self) -> None:
        missed = sorted(set(self.listed) - set(self.hashes))
        if missed:
            raise m.MuseumDataError(f"{len(missed)} listed files were not read, such as {missed[0]}")


def version(entity: str, family: str, title: str, kind: str, payload: dict[str, Any]) -> DocumentVersion:
    """One record as a version, in the shape the records source gives its versions."""
    return DocumentVersion(
        entity=entity, family=family, version=family, issued_at=m.ISSUED, doc_kind=kind, title=title[:300],
        blocks=[DocumentBlock("title", "title", title or family, {})],
        values=[DocumentValue(key="record", name=kind, payload={k: v for k, v in payload.items() if v is not None})])


def museum_versions(files: MuseumFiles, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per record of the museums' open data, source by source, as they are read."""
    note = {k: m.terms_note(files.raw(key).decode("utf-8"), key) for k, key in m.NOTES.items()}
    keys = list(files.listed)
    units = ((unit, files.raw(f"{m.SMITHSONIAN}/{unit}/index.txt").decode("utf-8"),
              [(key.rsplit("/", 1)[-1], lambda key=key: files.raw(key)) for key in keys
               if key.startswith(f"{m.SMITHSONIAN}/{unit}/") and not key.endswith("/index.txt")]) for unit in m.UNITS)
    yale = ((key, gzip.decompress(files.raw(key))) for key in keys if key.startswith(f"{m.YALE_OBJECTS}/"))
    readers = (lambda: m.mia_records(files.raw(m.MIA_TAR), note["github"], counts),
               lambda: m.moma_records(files.stream(m.MOMA_TABLE), note["github"], counts),
               lambda: m.nga_records(files.stream(m.NGA_PEOPLE), files.stream(m.NGA_LINKS), files.stream(m.NGA_OBJECTS), note["github"], counts),
               lambda: m.tate_records(files.stream(m.TATE_ARTISTS), files.stream(m.TATE_WORKS), note["github"], counts),
               lambda: m.smithsonian_records(units, note["smithsonian"], counts),
               lambda: m.yale_records(files.raw(m.YALE_IDS).decode("utf-8"), yale, note["yale"], counts))
    for reader in readers:
        for entity, family, title, kind, payload in reader():
            yield version(entity, family, title, kind, payload)
    files.check_all_read()


def summary(counts: collections.Counter) -> DocumentVersion:
    """Every row and file read and left out, as the last version of the run."""
    found = {k: counts[k] for k in sorted(counts)}
    return DocumentVersion(
        entity=SUMMARY_ENTITY, family=SUMMARY_KIND, version=SUMMARY_KIND, issued_at=m.ISSUED, doc_kind=SUMMARY_KIND,
        title="Museum records read and left out", blocks=[DocumentBlock("counts", "counts", json.dumps(found, sort_keys=True), {})],
        values=[DocumentValue(key="counts", name=SUMMARY_VALUE, payload=found)])


def pages(versions: Iterable[DocumentVersion], size: int = PAGE) -> Iterator[list[DocumentVersion]]:
    page: list[DocumentVersion] = []
    for one in versions:
        page.append(one)
        if len(page) >= size:
            yield page
            page = []
    if page:
        yield page


def page_facts(deployment: str, versions: Iterable[DocumentVersion], counts: collections.Counter,
               size: int = PAGE, paging: collections.Counter | None = None) -> Iterator[Any]:
    """The facts of each page in turn. A record's entity and family are its own, so a page's facts are
    the facts that record would have in a run of the whole: nothing supersedes across pages. The same
    version twice stops the run, as it does within one page. ``paging`` gets the number of pages and the
    largest; they are kept out of ``counts``, so the summary does not depend on the page size."""
    paging = collections.Counter() if paging is None else paging
    seen: set[tuple[str, str]] = set()
    for page in pages(versions, size):
        helper = DocumentVersionFacts(deployment, format_version=FORMAT_TEXT_STORE)
        for one in page:
            key = (one.entity, one.version)
            if key in seen:
                raise m.MuseumDataError(f"version {one.entity}/{one.version} appears twice")
            seen.add(key)
            helper.add(one)
        paging["pages"] += 1
        paging["largest_page"] = max(paging["largest_page"], len(page))
        yield from helper.facts()
    last = DocumentVersionFacts(deployment, format_version=FORMAT_TEXT_STORE)
    last.add(summary(counts))
    yield from last.facts()


class ProvenanceMuseums:
    """The museums' open data, one version per record, written page by page."""

    name = MUSEUMS_SOURCE
    profile = "discovery_crawl"
    probe_short_circuit_safe = True
    change_probe_kind = "content_hash"

    def __init__(self, *, deployment: str, data_root: Any, page_size: Any = PAGE) -> None:
        self.deployment, self.root, self.page_size = deployment, Path(str(data_root)), int(page_size)
        self.counts: collections.Counter = collections.Counter()
        self.paging: collections.Counter = collections.Counter()
        self.files_read: MuseumFiles | None = None
        self.change_probe = ContentHashProbe(
            content_items=lambda: m.files(self.root),
            config={"name": self.name, "profile": self.profile, "data_root": str(self.root)},
            emit_targets=[sys.modules[__name__], m])

    def run(self, run_id: Any, *, mode: str = "cursor", cursor: Any = None,
            since_progress: Any = None, **_: Any) -> SourceRun:
        del run_id, cursor, since_progress
        files = MuseumFiles(self.root)
        sealed = files.seal()
        self.files_read, self.counts, self.paging = files, collections.Counter(), collections.Counter()
        facts = page_facts(self.deployment, museum_versions(files, self.counts), self.counts, self.page_size, self.paging)
        return SourceRun(facts=facts, completed_scope=True, next_cursor={}, run_mode=mode,
                         applied_raw_token=self.change_probe.token_from_item_hashes(sealed),
                         applied_token_scope="global", applied_token_authority="exact")
