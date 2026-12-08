"""List museum paintings whose ownership text records a wartime confiscation.

A read-only list, not a check and not a source: it publishes nothing and judges nothing. The
war-gap check stops at its scope, so a painting acquired by 1945 or made after 1933 can record a
confiscation it never reads. This reads every step of every painting, with the same words the
check uses for a taking, in the step's own words as the check takes them, without web addresses
and citations, and keeps a step dated 1933 to 1945 or not dated at all.

    uv run --frozen python -m provenance_sources.confiscation_list <snapshot> [out.tsv]

Each row is the museum's own words, for a person to read.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterable, Iterator, NamedTuple, Optional

from provenance_checks.war_gap import _SEIZED, _prose

from . import records as rec

FIRST_YEAR, LAST_YEAR = 1933, 1945


class Case(NamedTuple):
    record: str
    title: str
    step: int
    years: str
    words: str


def _in_war(start: Optional[int], end: Optional[int]) -> bool:
    if start is None and end is None:
        return True
    low, high = start if start is not None else end, end if end is not None else start
    return low <= LAST_YEAR and high >= FIRST_YEAR


def cases(versions: Iterable[rec.DocumentVersion]) -> Iterator[Case]:
    for version in versions:
        painting = next((v for v in version.values if v.name == "museum_painting"), None)
        if painting is None:
            continue
        steps = [v.payload for v in version.values if v.name == "ownership_event"]
        if not steps and painting.payload.get("provenance_verbatim"):
            steps = [{"sequence": 0, "text_verbatim": painting.payload["provenance_verbatim"]}]
        for step in steps:
            words = str(step.get("text_verbatim") or "")
            start, end = step.get("start_year"), step.get("end_year")
            if _SEIZED.search(_prose(words)) and _in_war(start, end):
                years = "undated" if start is None and end is None else f"{start}-{end}"
                yield Case(version.entity.split(":", 1)[1], str(painting.payload.get("title")),
                           int(step["sequence"]), years, " ".join(words.split()))


def main(argv: list[str]) -> int:
    found = sorted(cases(rec.load_snapshot(Path(argv[0]).read_bytes())))
    lines = ["\t".join(("record", "title", "step", "years", "the museum's words"))]
    lines += ["\t".join(str(part).replace("\t", " ") for part in case) for case in found]
    body = "\n".join(lines) + "\n"
    if len(argv) > 1:
        Path(argv[1]).write_text(body, encoding="utf-8")
    else:
        sys.stdout.write(body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
