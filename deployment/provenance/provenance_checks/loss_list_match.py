"""Does an MNR notice or a museum record plausibly match an entry of the French loss list?

The reader has already compared the record with the list, on artist and title, and on size where
both state one. The outcome is a lead for a person to read. An entry is a claim by whoever reported
the loss, and a match says nothing about who owned the work. No match does not clear a record: the
list is incomplete and its machine reading has errors. With no named artist or no title words, there
is nothing to compare."""


def loss_list_match(*, subject, groups, settings):
    del settings
    if not subject.get("a_can_check"):
        return None
    if subject.get("a_held_before_war"):
        return {"outputs": {"loss": "no_match", "detail": "in a museum before 1939, so not compared"}, "depends_on": []}
    candidates = groups["candidates"]
    if not candidates:
        return {"outputs": {"loss": "no_match", "detail": None}, "depends_on": []}
    candidates = sorted(candidates, key=lambda c: int(c["a_candidate_no"]))
    best = candidates[0]
    carried = " (carried from the row above)" if best.get("a_artist_basis_entry") in ("ditto", "blank") else ""
    told = (f"{best.get('a_artist_listed')}{carried}: {best.get('a_title_listed')}, listed by {best.get('a_reporter_listed') or 'an unread name'}"
            f" ({best.get('a_volume')}, PDF page {best.get('a_pdf_page')}, no. {best.get('a_number')})")
    return {"outputs": {"loss": "possible_match", "detail": told[:500]}, "depends_on": [c["id"] for c in candidates]}
