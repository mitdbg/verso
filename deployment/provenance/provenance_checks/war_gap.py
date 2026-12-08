"""Does a museum's ownership history span the war years, for a painting the museum acquired
after them?

The history spans the window only when dated steps reach from the start of the window to its
end, with no more than ``max_break`` years of the window uncovered in total. The breaks are
summed, and only years inside the window count: a break from 1913 to 1936 leaves three.

Inside the window only a firm date counts. "By", "before", "after", "circa" or a decade are not
firm, nor a step the museum marks uncertain, nor a step whose words hedge. A span of years is
firm only when its words state both years for one holder: "J. Paul Getty; 1941 - 1970". A stored
span the text does not state, a year that only sits in a side note, or a step naming several
holders in turn, proves nothing about the years between. A painting outside the question gets
out_of_scope, never a pass. Scope is tested first. Next, a painting in scope with a step recording
confiscation in the window, or an undated one, gets seized: that is for a person to read,
whatever the dates. Only the step's own words count: a web address, a bracket that only cites a
source, or a sentence that opens by citing one records nothing.
A break counts toward a finding only when the history leaves it open, and a finding needs more
than ``max_break`` such years in total. A step that is undated or not
firm may fill it, and then even a short break is not a pass. A named holder before it may simply have kept the painting: someone who
bought it in 1929 and left it to a museum in 1963 has no step during the war, and no gap.
This check reads English. For Danish, Dutch and French steps the reader says in ``event_type``
what it made of them: ``holding`` is a holder in words this check cannot see, ``unread`` means
the words were not understood. An unread step is no firm date and carries no pass, and a break
beside one gets unread, never open: words not understood are not silence."""
import re

LOOSE = ("by", "before", "after", "circa", "decade")
HOLDING, UNREAD = "holding", "unread"
#: Longer than this is a stored life span or a note, not one holding.
MAX_SPAN = 30
_HEDGED = re.compile(r"\bc\.\s*\d|\bca\.|\bcirca\b|\babout \d|\b[Pp]ossibly\b|\b[Pp]robably\b|\b[Uu]nknown\b")
#: A sentence that ends and another that starts: several holders in one step.
_SEVERAL = re.compile(r"[a-z]{3,}\.\s+[A-Z]|\d;\s+[A-Z]")
#: Words that record a taking, in English or German.
_SEIZED = re.compile(r"confiscat|seiz|looted|plunder|requisition|stolen|beschlagnahm|Einsatzstab|forced sale|arisiert",
                     re.IGNORECASE)
_URL = re.compile(r"(?:https?://|www\.)[^\s)\]]+", re.IGNORECASE)
_BRACKET = re.compile(r"[(\[]([^()\[\]]*)[)\]]")
_CITES = re.compile(r"(?:see|cf\.?|voir|vgl\.?|zie|jf\.?|jfr\.?|ifgl\.?|source|registre|ref\.?|lit\.?|bibl\w*|archives?)\b", re.IGNORECASE)
_ENDS_ON_A_PAGE = re.compile(r"(?:\bpp?\.|\bnos?\.|\bnr\.|n°)\s*\d[\d\s,.-]*$")
#: In lower case a word of taking is a statement, not a title: "Looted Art, p. 12" cites, "confiscated 1941" states.
_STATED = re.compile(_SEIZED.pattern)
#: A citation with no bracket, to the end of its sentence.
_CITED_SENTENCE = re.compile(r"(?:^|[.;,]\s*)(?i:see|cf\.|voir|vgl\.|jf\.|jfr\.)\s[^.;]*")
#: A bracket that opens after the start of the text is a side note.
_SIDE_NOTE = re.compile(r"[(\[][^)\]]*[)\]]")
_HOLDER = re.compile(
    r"\bby descent\b|\bby inheritance\b|\bby gift\b|\bbequeathed\b|\bdescended\b|[Pp]rivate [Cc]ollect"
    r"|\bto (?:his|her|their|the artist)\b"
    r"|\b(?:by|to|with|for) (?:the |Mr\.? |Mrs\.? |Miss |Dr\.? |General |Sir )?[\"\u201c]?[A-Z]"
    r"|^(?:\[\d+\] )?(?:[Pp]ossibly |[Pp]robably )?(?:[A-Z][\w.]* ){1,4}[A-Z][\w.]*,"
    r"|^(?:\[\d+\] )?(?:[Pp]ossibly |[Pp]robably )[A-Z]"
    r"|^(?:\[\d+\] )?(?:[Hh]is|[Hh]er|[Tt]heir) (?:son|daughter|wife|widow|sister|brother|heirs?|family)\b"
    r"|\bgiven to\b"
    r"|[a-z]\.\s+[A-Z][\w-]+ [A-Z][\w-]+"
    r"|^(?:by \d{4} - )")


def _years(event):
    start, end = event.get("a_start_year"), event.get("a_end_year")
    if start is None and end is None:
        return None
    return (start if start is not None else end, end if end is not None else start)


def _only_cites(inside: str) -> bool:
    """Is a bracket empty, or only a citation? It opens by citing, or ends on a page. One that
    states a taking, or opens on a word of taking, stays."""
    inside = inside.strip()
    if not inside:
        return True
    if _STATED.search(inside) or _SEIZED.match(inside):
        return False
    return bool(_CITES.match(inside) or _ENDS_ON_A_PAGE.search(inside))


def _prose(text: str) -> str:
    """The step without web addresses and citations. Brackets go from the inside out, so one that
    held a web address goes once it is empty. A citing sentence that states a taking stays too."""
    body = _URL.sub(" ", text)
    while True:
        cut = _BRACKET.sub(lambda hit: " " if _only_cites(hit.group(1)) else hit.group(0), body)
        if cut == body:
            return _CITED_SENTENCE.sub(lambda hit: hit.group(0) if _STATED.search(hit.group(0)) else " ", body)
        body = cut


def _unread(event) -> bool:
    return event.get("a_event_type") == UNREAD


def _firm(event) -> bool:
    years = _years(event)
    text = event.get("a_text_verbatim") or ""
    if (years is None or event.get("a_date_qualifier") in LOOSE or event.get("a_uncertain") or _HEDGED.search(text)
            or _unread(event)):
        return False
    if years[0] == years[1]:
        return True
    body = text[:1] + _SIDE_NOTE.sub(" ", text[1:])
    return (years[1] - years[0] <= MAX_SPAN and str(years[0]) in body and str(years[1]) in body
            and not _SEVERAL.search(text))


def _names_holder(event) -> bool:
    if event.get("a_party_role") in ("owner", "collector") and event.get("a_party_name"):
        return True
    return event.get("a_event_type") == HOLDING or bool(_HOLDER.search(event.get("a_text_verbatim") or ""))


def _overlaps(event, low, high) -> bool:
    years = _years(event)
    return years is not None and years[0] < high and years[1] > low


def _ordered(events):
    """In history order: some museums list the latest step first."""
    ordered = sorted(events, key=lambda e: (e.get("a_sequence") or 0, e["id"]))
    dated = [_years(e)[0] for e in ordered if _years(e)]
    return ordered[::-1] if len(dated) > 1 and dated[0] > dated[-1] else ordered


def _breaks(anchors, first, last):
    """Each break as (years inside the window, reach, prior anchor, following anchor)."""
    found = []
    reach, prior = anchors[0][1], anchors[0]
    for anchor in anchors[1:]:
        inside = min(anchor[0], last) - max(reach, first)
        if inside > 0:
            found.append((inside, reach, prior, anchor))
        if anchor[1] >= reach:
            reach, prior = anchor[1], anchor
    return found


def _spans(anchors, first, last, max_break) -> bool:
    return (bool(anchors) and anchors[0][0] <= first and max(a[1] for a in anchors) >= last
            and sum(b[0] for b in _breaks(anchors, first, last)) <= max_break)


def war_gap(*, subject, groups, settings):
    first, last = int(settings["first_year"]), int(settings["last_year"])
    max_break = int(settings["max_break"])
    made, acquired = subject.get("a_made_year"), subject.get("a_acquisition_year")
    done = {"detail": None}
    if made is None or made >= first or (acquired is not None and acquired <= last):
        return {"outputs": {"war_gap": "out_of_scope", **done}, "depends_on": []}
    events = _ordered(groups["events"])
    seized = [e for e in events if _SEIZED.search(_prose(e.get("a_text_verbatim") or ""))
              and (_years(e) is None or _overlaps(e, first - 1, last + 1))]
    if seized:
        return {"outputs": {"war_gap": "seized", **done}, "depends_on": [e["id"] for e in seized]}
    anchors = []  # (start, end, position, event)
    for position, event in enumerate(events):
        years = _years(event)
        if years is None or event.get("a_uncertain") or years[1] - years[0] > MAX_SPAN:
            continue
        inside = years[0] <= last and years[1] >= first
        if _firm(event) or not inside:
            anchors.append((years[0], years[1], position, event))
    if acquired is not None:
        anchors.append((acquired, acquired, len(events), None))
    anchors.sort(key=lambda a: (a[0], a[1], a[2]))
    if not anchors or anchors[0][0] > first:
        return {"outputs": {"war_gap": "no_prewar_record", **done}, "depends_on": [e["id"] for e in events]}
    if max(a[1] for a in anchors) < last:
        return {"outputs": {"war_gap": "undated", **done}, "depends_on": [e["id"] for e in events]}
    breaks = _breaks(anchors, first, last)
    used = [a[3]["id"] for a in anchors if a[3] is not None]
    uncovered = sum(b[0] for b in breaks)
    anchored = {a[2] for a in anchors}

    def filling(reach, prior, following):
        return [e for i, e in enumerate(events) if i not in anchored and (
            prior[2] < i < following[2] or _overlaps(e, reach, following[0]))]

    def unread_beside(prior, following):
        """The unread steps next to a break. In a list out of date order a step can belong to the
        break wherever it sits after the earlier of the two."""
        near = [prior[3], events[following[2] - 1] if following[2] > 0 else None, following[3]]
        if following[2] < prior[2]:
            near += events[following[2] + 1:]
        return sorted({e["id"] for e in near if e is not None and _unread(e)})

    if uncovered <= max_break:
        fill = [e for _, reach, prior, following in breaks for e in filling(reach, prior, following)]
        if fill:
            return {"outputs": {"war_gap": "undated", **done}, "depends_on": [e["id"] for e in fill]}
        unread = sorted({i for b in breaks for i in unread_beside(b[2], b[3])})
        read = [a for a in anchors if a[3] is None or not _unread(a[3])]
        if not _spans(read, first, last, max_break):  # a pass must stand without any unread date
            unread = unread or [a[3]["id"] for a in anchors if a not in read]
        if unread:
            return {"outputs": {"war_gap": "unread", **done}, "depends_on": unread}
        return {"outputs": {"war_gap": "spanned", **done}, "depends_on": used}
    judged = []  # (kind, years inside, reach, following year, what it rests on)
    for inside, reach, prior, following in breaks:
        fill = filling(reach, prior, following)
        next_in_list = events[following[2] - 1] if following[2] > 0 else None
        holders = [e for e in (prior[3], next_in_list) if e is not None and _names_holder(e)]
        unread = unread_beside(prior, following)
        if fill:
            judged.append(("undated", inside, reach, following[0], [e["id"] for e in fill]))
        elif holders:
            judged.append(("held_over", inside, reach, following[0], [e["id"] for e in holders]))
        elif unread:
            judged.append(("unread", inside, reach, following[0], unread))
        else:
            judged.append(("open", inside, reach, following[0],
                           [a[3]["id"] for a in (prior, following) if a[3] is not None]))
    left_open = [j for j in judged if j[0] == "open"]
    unexplained = sum(j[1] for j in left_open)
    told = f"{uncovered} of the window uncovered, {unexplained} of them unexplained"
    if unexplained > max_break:
        spans = "; ".join(f"{j[2]} to {j[3]}" for j in left_open)
        return {"outputs": {"war_gap": "open", "detail": f"{told}: {spans}"},
                "depends_on": sorted({i for j in left_open for i in j[4]})}
    for kind in ("undated", "held_over", "unread", "open"):
        found = [j for j in judged if j[0] == kind]
        if found:
            outcome = "undated" if kind == "open" else kind
            return {"outputs": {"war_gap": outcome, "detail": told},
                    "depends_on": sorted({i for j in found for i in j[4]})}
    raise AssertionError("a break with no kind")
