"""Does an MNR notice's Munich number agree with what Wikidata states for that MNR record?

The notice's number is an extraction, so a wrong one is a fault of the reading as often as of
either record. Absence says nothing: a notice with no number read, or an MNR record with no
number in Wikidata, is a cannot tell, never a disagreement.

Two numbers fit when their bases match and their sub-numbers do not conflict: 11140 fits
11140/1, because one record is only less precise.

A notice also yields Linz, dealer, sale and convoy numbers, and on the real notices nearly every
mismatch was one of those. So when a notice has a number tied to the Munich depot, only those
count: another number that happens to fit proves nothing. With none, any number that fits is an
agreement but a mismatch says nothing. With one, a mismatch is a disagreement. With several,
nothing says which is meant."""
import re


def _parts(text):
    base, _, sub = re.sub(r"\s", "", str(text)).upper().partition("/")
    return base.lstrip("0") or "0", sub


def fits(a, b):
    (base_a, sub_a), (base_b, sub_b) = _parts(a), _parts(b)
    return base_a == base_b and (not sub_a or not sub_b or sub_a == sub_b)


def mnr_number(*, subject, groups, settings):
    del subject, settings
    read, stated = groups["numbers"], groups["stated"]
    if not read or not stated:
        return None
    depot = [r for r in read if r.get("a_names_depot")]
    hits = [(r, s) for r in depot or read for s in stated
            if fits(r.get("a_number"), s.get("a_number_verbatim"))]
    if hits:
        return {"outputs": {"number": "agrees", "detail": None},
                "depends_on": sorted({row["id"] for pair in hits for row in pair})}
    if not depot:
        return None
    told = (f"notice {', '.join(sorted(str(r.get('a_number')) for r in depot))}; "
            f"Wikidata {', '.join(sorted(str(s.get('a_number_verbatim')) for s in stated))}")
    bases = {_parts(r.get("a_number"))[0] for r in depot}
    return {"outputs": {"number": "disagrees" if len(bases) == 1 else "several", "detail": told},
            "depends_on": sorted(row["id"] for row in [*depot, *stated])}
