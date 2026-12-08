"""Polite, resume-safe download of property-card images.

Rules (the owner's, for NARA's servers):

* one request at a time over one kept-alive connection per host;
* a pause between requests (default 1 s), longer after an error;
* a descriptive User-Agent with a contact address;
* the run **stops** (``StopHarvest``) on HTTP 403, on repeated HTTP 429,
  and when free disk falls under a floor (200 GiB by default); it does not
  try harder;
* each body is checked before it is written: the content type must be
  JPEG and the size must equal NARA's ``objectFileSize`` when NARA gives one;
  a mismatch is a recorded failure, never a stored file;
* layout ``<out>/<series>/roll-<NNN>/<naid>-<side>-<filename>`` with one
  append-only manifest per series (``<out>/<series>/images.jsonl``: path,
  NAID, side, URL, bytes, SHA-256, time);
* resume from the manifests: a file listed there whose size on disk matches
  is skipped without re-hashing (``verify=True`` re-hashes);
* a file is written to ``.part`` and renamed only when complete.

Images stay out of git and out of the database.

Pilot sampling (``pilot_sample``) is deterministic: a seeded, roll-stratified
draw, so the same index gives the same pilot.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import random
import shutil
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

USER_AGENT = os.environ.get("VERSO_USER_AGENT", "Verso research (https://github.com/mitdbg/verso)")
MIN_FREE_BYTES = 200 * 1024**3


class StopHarvest(RuntimeError):
    """Stop the whole run (403, repeated 429, low disk); never retried."""


def pilot_sample(cards: Iterable[dict[str, Any]], *, series: str, n: int, seed: int,
                 classification_key: str | None = None) -> list[dict[str, Any]]:
    """Draw ``n`` cards of one series, spread evenly across microfilm rolls.

    Rolls are visited round-robin in a seeded order; within a roll cards are
    drawn in a seeded order. Only cards with at least one image qualify.
    """
    by_roll: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for c in cards:
        if c["series"] != series or not c.get("images"):
            continue
        if classification_key is not None and c.get("classification_key") != classification_key:
            continue
        by_roll[c.get("roll")].append(c)
    rng = random.Random(seed)
    rolls = sorted(by_roll, key=lambda r: (r is None, r))
    for r in rolls:
        by_roll[r].sort(key=lambda c: c["naid"])
        rng.shuffle(by_roll[r])
    rng.shuffle(rolls)
    out: list[dict[str, Any]] = []
    while len(out) < n and any(by_roll[r] for r in rolls):
        for r in rolls:
            if by_roll[r] and len(out) < n:
                out.append(by_roll[r].pop())
    return out


@dataclass
class Fetched:
    body: bytes
    content_type: str


class PoliteFetcher:
    """Sequential HTTPS GETs over one kept-alive connection per host."""

    def __init__(self, *, pause_s: float = 1.0, timeout_s: float = 60.0, max_429: int = 3,
                 sleep: Callable[[float], None] = time.sleep,
                 connect: Callable[[str, float], http.client.HTTPConnection] | None = None) -> None:
        self.pause_s = pause_s
        self.timeout_s = timeout_s
        self.max_429 = max_429
        self._sleep = sleep
        self._connect = connect or (lambda host, t: http.client.HTTPSConnection(host, timeout=t))
        self._conns: dict[str, http.client.HTTPConnection] = {}
        self._last = 0.0
        self._consecutive_429 = 0
        self.requests = 0

    def get(self, url: str) -> Fetched:
        wait = self.pause_s - (time.monotonic() - self._last)
        if wait > 0:
            self._sleep(wait)
        parts = urlsplit(url)
        path = parts.path + (("?" + parts.query) if parts.query else "")
        for attempt in range(3):
            conn = self._conns.get(parts.netloc)
            if conn is None:
                conn = self._conns[parts.netloc] = self._connect(parts.netloc, self.timeout_s)
            try:
                conn.request("GET", path, headers={"User-Agent": USER_AGENT, "Accept": "image/jpeg,*/*"})
                resp = conn.getresponse()
                body = resp.read()
            except (OSError, http.client.HTTPException):
                conn.close()
                self._conns.pop(parts.netloc, None)
                self._sleep(self.pause_s * (4 ** (attempt + 1)))
                continue
            finally:
                self._last = time.monotonic()
                self.requests += 1
            if resp.status == 200:
                self._consecutive_429 = 0
                return Fetched(body, (resp.getheader("Content-Type") or "") if hasattr(resp, "getheader") else "")
            if resp.status == 403:
                raise StopHarvest(f"HTTP 403 for {url}: access refused; stopping the run")
            if resp.status == 429:
                self._consecutive_429 += 1
                if self._consecutive_429 >= self.max_429:
                    raise StopHarvest(f"{self._consecutive_429} consecutive HTTP 429 responses; stopping the run")
                self._sleep(self.pause_s * (8 ** (attempt + 1)))
                continue
            if resp.status in (500, 502, 503, 504):
                self._sleep(self.pause_s * (8 ** (attempt + 1)))
                continue
            raise RuntimeError(f"HTTP {resp.status} for {url}")
        raise RuntimeError(f"gave up after 3 attempts: {url}")


def local_name(naid: int, side: int, image: dict[str, Any]) -> str:
    return f"{naid}-{side}-{image.get('filename') or 'image.jpg'}"


def image_relpath(card: dict[str, Any], side: int, image: dict[str, Any]) -> str:
    """``<series>/roll-<NNN>/<naid>-<side>-<filename>``."""
    roll = image.get("roll") if image.get("roll") is not None else card.get("roll")
    roll_dir = f"roll-{roll:03d}" if isinstance(roll, int) else "roll-unknown"
    return f"{card['series']}/{roll_dir}/{local_name(card['naid'], side, image)}"


def load_manifests(out_dir: Path) -> dict[str, dict[str, Any]]:
    """All series manifests under ``out_dir``, keyed by relative path."""
    done: dict[str, dict[str, Any]] = {}
    for manifest in sorted(out_dir.glob("*/images.jsonl")):
        for line in manifest.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                done[row["path"]] = row
    return done


def _is_jpeg(content_type: str, body: bytes) -> bool:
    return content_type.split(";")[0].strip().lower() in ("image/jpeg", "image/jpg") and body[:3] == b"\xff\xd8\xff"


def download_cards(cards: list[dict[str, Any]], out_dir: Path, fetcher: Any, *,
                   min_free_bytes: int = MIN_FREE_BYTES, verify: bool = False,
                   disk_free: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
                   log: Callable[[str], None] = print) -> dict[str, Any]:
    """Download every image of every card; return counts (and why it stopped, if it did)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    done = load_manifests(out_dir)
    counts: dict[str, Any] = {"fetched": 0, "skipped": 0, "failed": 0, "bytes": 0, "stopped": None}
    manifests: dict[str, Any] = {}
    try:
        for card in cards:
            for side, image in enumerate(card["images"]):
                rel = image_relpath(card, side, image)
                target = out_dir / rel
                prior = done.get(rel)
                if prior and target.exists() and target.stat().st_size == prior["bytes"]:
                    if not verify or hashlib.sha256(target.read_bytes()).hexdigest() == prior["sha256"]:
                        counts["skipped"] += 1
                        continue
                if disk_free(out_dir) < min_free_bytes:
                    raise StopHarvest(f"free disk under {min_free_bytes / 1024**3:.0f} GiB; stopping the run")
                url = image.get("download_url") or image["url"]
                try:
                    got = fetcher.get(url)
                except RuntimeError as exc:
                    if isinstance(exc, StopHarvest):
                        raise
                    counts["failed"] += 1
                    log(f"failed {card['naid']} side {side}: {exc}")
                    continue
                expected = image.get("bytes")
                if not _is_jpeg(got.content_type, got.body):
                    counts["failed"] += 1
                    log(f"failed {card['naid']} side {side}: not a JPEG ({got.content_type!r})")
                    continue
                if expected and len(got.body) != expected:
                    counts["failed"] += 1
                    log(f"failed {card['naid']} side {side}: {len(got.body)} bytes, NARA lists {expected}")
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                part = target.with_name(target.name + ".part")
                part.write_bytes(got.body)
                os.replace(part, target)
                row = {"path": rel, "file": target.name, "naid": card["naid"], "series": card["series"],
                       "roll": image.get("roll"), "side": side, "url": url, "bytes": len(got.body),
                       "sha256": hashlib.sha256(got.body).hexdigest(),
                       "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
                series = card["series"]
                if series not in manifests:
                    (out_dir / series).mkdir(parents=True, exist_ok=True)
                    manifests[series] = (out_dir / series / "images.jsonl").open("a")
                manifests[series].write(json.dumps(row) + "\n")
                manifests[series].flush()
                counts["fetched"] += 1
                counts["bytes"] += len(got.body)
    except StopHarvest as exc:
        counts["stopped"] = str(exc)
        log(f"stopped: {exc}")
    finally:
        for f in manifests.values():
            f.close()
    return counts
