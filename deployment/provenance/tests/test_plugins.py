"""The deterministic checks of the wartime_provenance pack, case by case."""
import pytest

from tests import _paths  # noqa: F401

from provenance_checks.artist_seen import artist_seen  # noqa: E402
from provenance_checks.card_found import card_found  # noqa: E402
from provenance_checks.holders import holders  # noqa: E402
from provenance_checks.ledger_dates import ledger_dates  # noqa: E402
from provenance_checks.ledger_price import ledger_price  # noqa: E402
from provenance_checks.mnr_number import mnr_number  # noqa: E402
from provenance_checks.object_kind import object_kind  # noqa: E402
from provenance_checks.size_fit import size_fit  # noqa: E402
from provenance_checks.war_gap import war_gap  # noqa: E402

SIZE = {"tolerance_cm": "5", "tolerance_share": "0.1"}
GAP = {"first_year": "1933", "last_year": "1945", "max_break": "5"}
ARTIST = {"min_ratio": "0.7"}


def row(id_="n1", **attrs):
    return {"id": id_, **{f"a_{k}": v for k, v in attrs.items()}}


def card(id_="c1", match_kind="exact", sub_number=None, sub_basis="stated", **attrs):
    return row(id_, match_kind=match_kind, sub_number=sub_number, sub_basis=sub_basis, **attrs)


def out(result, name):
    return result["outputs"][name]


def test_card_found_never_finds_absence():
    item = row(number_verbatim="909")
    assert out(card_found(subject=item, groups={"cards": [card()]}, settings={}), "card") == "found"
    assert out(card_found(subject=item, groups={"cards": [card(match_kind="range")]}, settings={}),
               "card") == "in_a_range"
    assert card_found(subject=item, groups={"cards": []}, settings={}) is None
    assert card_found(subject=item, groups={"cards": [card(match_kind="range_unsure")]}, settings={}) is None


def test_a_sub_number_needs_its_own_card():
    item = row(number_verbatim="909/4", object_type="painting", heights_cm='["16"]', widths_cm='["23"]',
               creator_name='["Giacomo Guardi"]')
    text = "Author: Guardi " + "x" * 200
    sibling = card(sub_number="1", object_kind="painting", height_cm="16", width_cm="23", card_text=text)
    own = card("c2", sub_number="4", object_kind="drawing", height_cm="70", width_cm="90",
               card_text="Author: Rembrandt " + "x" * 200)
    groups = {"cards": [sibling]}
    assert card_found(subject=item, groups=groups, settings={}) is None
    assert object_kind(subject=item, groups=groups, settings={}) is None
    assert size_fit(subject=item, groups=groups, settings=SIZE) is None
    assert artist_seen(subject=item, groups=groups, settings=ARTIST) is None
    groups = {"cards": [sibling, own]}
    assert out(object_kind(subject=item, groups=groups, settings={}), "kind_fit") == "differs"
    assert out(size_fit(subject=item, groups=groups, settings=SIZE), "size_fit") == "differs"
    assert out(artist_seen(subject=item, groups=groups, settings=ARTIST), "artist") == "absent"


def test_a_refused_size_has_its_own_result():
    item = row(sizes_verbatim='{"height": [["+9", "Q712226"]], "width": [["+1", "Q174728"]]}')
    cards = [card(height_cm="70", width_cm="90")]
    assert out(size_fit(subject=item, groups={"cards": cards}, settings=SIZE), "size_fit") == "refused"
    # One side stated is no refusal: there was never a size to compare.
    item = row(sizes_verbatim='{"height": [["+9", "Q174728"]]}', heights_cm='["9"]')
    assert size_fit(subject=item, groups={"cards": cards}, settings=SIZE) is None


def test_a_depot_tail_alone_decides_nothing():
    item = row(number_verbatim="909/4", object_type="painting", heights_cm='["16"]', widths_cm='["23"]')
    tail = card(sub_number="4", sub_basis="depot_tail", object_kind="drawing", height_cm="70", width_cm="90")
    assert card_found(subject=item, groups={"cards": [tail]}, settings={}) is None
    assert object_kind(subject=item, groups={"cards": [tail]}, settings={}) is None
    assert size_fit(subject=item, groups={"cards": [tail]}, settings=SIZE) is None


def test_a_range_says_nothing_about_a_sub_number():
    item = row(number_verbatim="909/4")
    assert card_found(subject=item, groups={"cards": [card(match_kind="range")]}, settings={}) is None


def test_a_range_card_gives_no_full_result():
    item = row(number_verbatim="102", object_type="painting", heights_cm='["16"]', widths_cm='["23"]')
    ranged = card(match_kind="range", object_kind="drawing", height_cm="70", width_cm="90")
    assert object_kind(subject=item, groups={"cards": [ranged]}, settings={}) is None
    assert size_fit(subject=item, groups={"cards": [ranged]}, settings=SIZE) is None


def test_object_kind():
    painting = row(object_type="painting")
    assert out(object_kind(subject=painting, groups={"cards": [card(object_kind="ptg")]}, settings={}),
               "kind_fit") == "fits"
    differs = object_kind(subject=painting, groups={"cards": [card(object_kind="sculpture")]}, settings={})
    assert out(differs, "kind_fit") == "differs" and "sculpture" in out(differs, "detail")
    assert out(object_kind(subject=painting, groups={"cards": [card("a", object_kind="drawing"),
                                                               card("b", object_kind="painting")]},
                           settings={}), "kind_fit") == "fits"
    assert object_kind(subject=painting, groups={"cards": [card()]}, settings={}) is None
    assert object_kind(subject=row(object_type="Q1"), groups={"cards": [card(object_kind="print")]},
                       settings={}) is None


def test_object_kind_reads_the_card_but_not_the_word_painted():
    painting = row(object_type="painting")
    wrong_catalogue = card(object_kind="tapestrie", card_text="Classification paintings Property Card Art")
    assert out(object_kind(subject=painting, groups={"cards": [wrong_catalogue]}, settings={}), "kind_fit") == "fits"
    tile = card(object_kind="ceramic", card_text="Classification Ceramics Potter, painted tile")
    assert out(object_kind(subject=painting, groups={"cards": [tile]}, settings={}), "kind_fit") == "differs"


def test_size_fit_in_either_order_any_size_and_tolerance():
    item = row(heights_cm='["61"]', widths_cm='["79.5"]')
    swapped = [card(height_cm="79", width_cm="60")]
    assert out(size_fit(subject=item, groups={"cards": swapped}, settings=SIZE), "size_fit") == "fits"
    far = [card(height_cm="30", width_cm="40")]
    assert out(size_fit(subject=item, groups={"cards": far}, settings=SIZE), "size_fit") == "differs"
    # A second stated size fits.
    two = row(heights_cm='["61", "30"]', widths_cm='["79.5", "40"]')
    assert out(size_fit(subject=two, groups={"cards": far}, settings=SIZE), "size_fit") == "fits"
    # Just within: 10% of 200 is 20.
    big = row(heights_cm='["200"]', widths_cm='["100"]')
    assert out(size_fit(subject=big, groups={"cards": [card(height_cm="181", width_cm="96")]},
                        settings=SIZE), "size_fit") == "fits"
    assert size_fit(subject=row(heights_cm='["61"]'), groups={"cards": far}, settings=SIZE) is None
    assert size_fit(subject=item, groups={"cards": [card()]}, settings=SIZE) is None


def test_artist_seen_survives_misreading_and_short_text():
    text = "Classification Painting Author: G.V.d. Eeckhoud Holland " + "x" * 200
    subject = row(creator_name='["Gerbrand van den Eeckhout"]')
    assert out(artist_seen(subject=subject, groups={"cards": [card(card_text=text)]}, settings=ARTIST),
               "artist") == "seen"
    other = "Classification Painting Author: Rembrandt " + "x" * 200
    assert out(artist_seen(subject=subject, groups={"cards": [card(card_text=other)]}, settings=ARTIST),
               "artist") == "absent"
    assert artist_seen(subject=subject, groups={"cards": [card(card_text="short")]}, settings=ARTIST) is None


@pytest.mark.parametrize("name", ["anonymous", "Master of Budapest", "Meister von Hohenfurth", "Unbekannt"])
def test_a_name_that_is_no_person_is_no_artist(name):
    subject = row(creator_name=f'["{name}"]')
    assert artist_seen(subject=subject, groups={"cards": [card(card_text="Author: Rembrandt " + "x" * 200)]},
                       settings=ARTIST) is None


def ev(seq, start=None, end=None, **more):
    return row(f"e{seq}", sequence=seq, start_year=start, end_year=end, date_qualifier="year", **more)


SALE = {"text_verbatim": "sale, Paris, no. 8"}


@pytest.mark.parametrize("made,acquired,events,want", [
    # At most five uncovered years in total.
    (1900, 1950, [ev(1, 1931, 1931), ev(2, 1934, 1934), ev(3, 1935, 1942, text_verbatim="Anna Weber; 1935 - 1942"),
                  ev(4, 1945, 1945)], "spanned"),
    (1900, 1950, [ev(1, 1920, 1948, text_verbatim="Anna Weber; 1920 - 1948")], "spanned"),
    # Only the years inside the window count: 1913 to 1936 leaves three.
    (1900, 1950, [ev(1, 1913, 1913, **SALE), ev(2, 1935, 1935), ev(3, 1936, 1944, text_verbatim="Anna Weber; 1936 - 1944"),
                  ev(4, 1945, 1945)], "spanned"),
    # Breaks are summed: 3, 5 and 4 uncovered years is twelve, though each is short.
    (1900, 1950, [ev(1, 1913, 1913, **SALE), ev(2, 1936, 1936, **SALE), ev(3, 1941, 1941, **SALE), ev(4, 1946, 1946)],
     "open"),
    # A chain of sales: the breaks sum to twelve, but only five are unexplained (nga:52161).
    (1900, 1950, [ev(1, 1900, 1900, **SALE), ev(2, text_verbatim="(Durand-Ruel, Paris)"), ev(3, 1935, 1935, **SALE),
                  ev(4, text_verbatim="M.P. Voute, Amsterdam"), ev(5, 1937, 1937, **SALE), ev(6, 1942, 1942, **SALE),
                  ev(7, 1942, 1942, party_name="Ailsa Bruce", party_role="owner"), ev(8, 1950, 1950)], "undated"),
    # Every break is judged, not only the largest: the second is the open one (nga:66439).
    (1900, 1967, [ev(1, 1915, 1915, party_name="Richard Buhler", party_role="owner"), ev(2, 1939, 1939, **SALE),
                  ev(3, 1967, 1967)], "open"),
    # A taking in the window never passes.
    (1900, 1950, [ev(1, 1932, 1932), ev(2, 1933, 1937, text_verbatim="Museum, Hannover; 1933 - 1937"),
                  ev(3, 1937, 1937, text_verbatim="confiscated by German government, 1937"),
                  ev(4, 1937, 1944, text_verbatim="Karl Weber; 1937 - 1944"), ev(5, 1945, 1945)], "seized"),
    # Nor does it become a finding: a person reads it.
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1938, 1938, text_verbatim="seized by the Gestapo, 1938"),
                  ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, text_verbatim="confiscated"), ev(3, 1950, 1950)], "seized"),
    # A word in a web address or a citation records nothing.
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale, 1943 (https://www.google.com/search?q=anna+weber+looted&rlz=1)"),
                  ev(3, 1950, 1950)], "open"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale, 1943 (www.example.org/seized/1943)"),
                  ev(3, 1950, 1950)], "open"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale, 1943 (see Weber, Looted Art Database, no. 12)"),
                  ev(3, 1950, 1950)], "open"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale, 1943 [cf. Stolen Art, 1998]"),
                  ev(3, 1950, 1950)], "open"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale, 1943 (Weber 2009, Looted Art, p. 12)"),
                  ev(3, 1950, 1950)], "open"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale, 1943. See The Plundered Collections, p. 5"),
                  ev(3, 1950, 1950)], "open"),
    # The step's own words still count, in a bracket or beside a citation.
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale (confiscated 1943)"), ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale (Vienna 1943, confiscated by the Gestapo)"),
                  ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="seized 1943 (see Weber 2009, https://example.org/a)"),
                  ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale, 1938. See note 3. Confiscated by the ERR, 1943"),
                  ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale, 1943 (source: seized by the Gestapo)"),
                  ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale (Vienna 1943, seized by the Gestapo, p. 12)"),
                  ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale, see note 3, confiscated by the ERR, 1943"),
                  ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale (see note: confiscated by the Gestapo, 1943)"),
                  ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale (Rothschild, confiscated 1943, ERR no. 12)"),
                  ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale (Confiscated 1943, no. 12)"),
                  ev(3, 1950, 1950)], "seized"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1943, 1943, text_verbatim="sale, 1943 (Source: Looted Art Register)"),
                  ev(3, 1950, 1950)], "open"),
    # Words the reader did not understand are no silence, on either side of the break.
    (1900, 1950, [ev(1, 1920, 1920, event_type="unread", text_verbatim="noget skete"), ev(2, 1950, 1950)], "unread"),
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1950, 1950, event_type="unread", text_verbatim="noget skete")], "unread"),
    # Listed just before the next dated step, though another step comes first by date.
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1910, 1910, event_type="unread", text_verbatim="noget skete"), ev(3, 1950, 1950)],
     "unread"),
    # Out of list order the step may sit anywhere after the one before the break.
    (1900, 1960, [ev(1, 1900, 1900, **SALE), ev(2, 1950, 1950, **SALE), ev(3, 1920, 1920, **SALE),
                  ev(4, event_type="unread", text_verbatim="noget skete")], "unread"),
    (1900, 1960, [ev(1, 1900, 1900, **SALE), ev(2, 1950, 1950, **SALE), ev(3, event_type="unread", text_verbatim="noget skete"),
                  ev(4, 1920, 1920, **SALE)], "unread"),
    (1900, 1950, [ev(1, 1931, 1931, **SALE), ev(2, 1936, 1945, text_verbatim="Anna Weber; 1936 - 1945"), ev(3, 1932, 1932, **SALE),
                  ev(4, event_type="unread", text_verbatim="noget skete")], "unread"),
    # Nor are they a firm date: the dates do not connect through them.
    (1900, 1950, [ev(1, 1931, 1931), ev(2, 1933, 1944, event_type="unread", text_verbatim="Anna Weber; 1933 - 1944"),
                  ev(3, 1945, 1945)], "undated"),
    # And a pass cannot rest on one, even outside the window.
    (1900, 1950, [ev(1, 1932, 1932, event_type="unread", text_verbatim="noget skete"),
                  ev(2, 1935, 1945, text_verbatim="Anna Weber; 1935 - 1945")], "unread"),
    # A pass that stands without it keeps: an unread date far off changes nothing.
    (1900, 1950, [ev(1, 1750, 1750, event_type="unread", text_verbatim="noget skete"),
                  ev(2, 1920, 1948, text_verbatim="Anna Weber; 1920 - 1948")], "spanned"),
    # A holding in words only the reader saw counts like any named holder.
    (1900, 1950, [ev(1, 1920, 1920, event_type="holding", text_verbatim="Dansk privateje siden 1920"), ev(2, 1950, 1950)],
     "held_over"),
    # A sale the reader understood stays a break.
    (1900, 1950, [ev(1, 1920, 1920, event_type="sale", text_verbatim="auktion 1920"), ev(2, 1950, 1950)], "open"),
    # One break open beyond the limit is a finding, whatever the unread one beside it holds.
    (1900, 1950, [ev(1, 1920, 1920, **SALE), ev(2, 1941, 1941, **SALE), ev(3, 1943, 1943, event_type="holding", text_verbatim="x"),
                  ev(4, 1945, 1945, event_type="unread", text_verbatim="noget skete"), ev(5, 1946, 1946)], "open"),
    # An undated step in a tolerated break.
    (1900, 1946, [ev(1, 1932, 1932), ev(2, 1933, 1941, text_verbatim="Anna Weber; 1933 - 1941"), ev(3), ev(4, 1946, 1946)],
     "undated"),
    # A year only in a side note is not stated.
    (1900, 1950, [ev(1, 1930, 1941, text_verbatim="Galerie Simon, from 1930 (later renamed Leiris, 1941)"), ev(2, 1950, 1950)],
     "no_prewar_record"),
    # The step before the next dated one, in list order, may name the holder.
    (1900, 1963, [ev(1, 1929, 1929, **SALE), ev(2, 1932, 1932, **SALE),
                  ev(3, 1931, 1931, party_name="Chester Dale", party_role="owner"), ev(4, 1963, 1963)], "held_over"),
    # A second name inside a step.
    (1900, 1961, [ev(1, 1922, 1927, text_verbatim="sold, Paris, lot 98, as La Guitare. Flora Schofield, Chicago"),
                  ev(2, 1961, 1961)], "held_over"),
    (1900, 1950, [ev(1, 1913, 1913, **SALE), ev(2, 1939, 1939), ev(3, 1944, 1944), ev(4, 1950, 1950)], "open"),
    # A stored span the words do not state, or one naming several holders, proves nothing.
    (1900, 1958, [ev(0, 1925, 1925, **SALE), ev(1, 1930, 1958, text_verbatim="Max Liebermann [1847-1935], Berlin")], "undated"),
    (1900, 1958, [ev(0, 1925, 1925, **SALE), ev(1, 1930, 1958, text_verbatim="Bought by Bernheim-Jeune, Paris, in February 1930. Pierre Loeb, Paris. "
                                                  "Valentine Gallery, New York. Sold 1958")], "undated"),
    (1900, 1958, [ev(0, 1925, 1925, **SALE), ev(1, 1930, 1958, text_verbatim="Comte de Noailles, c. 1930 to 1958")], "undated"),
    (1900, 1958, [ev(0, 1925, 1925, **SALE), ev(1, 1930, 1941, text_verbatim="To A. Hebrard, 1930; Mrs. Workman, 1941")],
     "undated"),
    # A step out of list order still fills the break by its years.
    (1900, 1958, [ev(1, 1928, 1928, **SALE), ev(2, 1929, 1958, text_verbatim="Leonard Hanna, by bequest"),
                  ev(3, 1958, 1958), ev(4, 1924, 1924, **SALE)], "undated"),
    (1900, 1950, [ev(0, 1915, 1915, **SALE), ev(1, 1920, 1948, text_verbatim="Anna Weber, possibly 1920 to 1948")], "undated"),
    # One year inside the window is not the window: the case that used to pass.
    (1900, 1955, [ev(1, 1920, 1920, **SALE), ev(2, 1933, 1933, **SALE), ev(3, 1955, 1955)], "open"),
    # A date that only bounds a step fills nothing.
    (1900, 1950, [ev(1, 1930, 1930, **SALE), dict(ev(2, 1938, 1938), a_date_qualifier="by"), ev(3, 1950, 1950)],
     "undated"),
    # A step the museum marks uncertain fills nothing.
    (1900, 1950, [ev(1, 1930, 1930, **SALE), ev(2, 1938, 1938, uncertain=True), ev(3, 1950, 1950)], "undated"),
    # A stored life span is no holding.
    (1900, 1956, [ev(1, 1871, 1964, **SALE), ev(2, 1956, 1956)], "no_prewar_record"),
    (1900, 1950, [ev(1, 1920, 1925, **SALE), ev(2, 1950, 1950)], "open"),
    (1900, 1950, [ev(1, 1920, 1925, party_name="Chester Dale", party_role="owner"), ev(2, 1950, 1950)], "held_over"),
    (1900, 1950, [ev(1, 1920, 1925, party_name="Lafon", party_role="collector"), ev(2, 1950, 1950)], "held_over"),
    (1900, 1950, [ev(1, 1912, 1912, text_verbatim="purchased 1912 by the American Museum"), ev(2, 1950, 1950)],
     "held_over"),
    (1900, 1950, [ev(1, 1927, 1927, text_verbatim="by descent to his daughter, Marion Deering, 1927"),
                  ev(2, 1950, 1950)], "held_over"),
    (1900, 1950, [ev(1, 1920, 1920, text_verbatim="his son, M. Leon Walker, Lexington, from 1920"), ev(2, 1950, 1950)],
     "held_over"),
    (1900, 1950, [ev(1, 1892, 1892, text_verbatim="Private Collection; - 1892"), ev(2, 1950, 1950)], "held_over"),
    (1900, 1950, [ev(1, 1869, 1869, text_verbatim='sold 2 March 1869 by the artist to "M. Reitlinger."'),
                  ev(2, 1950, 1950)], "held_over"),
    (1900, 1950, [ev(1, 1920, 1925, **SALE), ev(2), ev(3, 1950, 1950)], "undated"),
    (1900, 1950, [ev(1), ev(2, 1950, 1950)], "no_prewar_record"),
    (1900, None, [ev(1, 1920, 1925, **SALE)], "undated"),
    # History listed latest first.
    (1900, 1950, [ev(1, 1950, 1950), ev(2), ev(3, 1920, 1925, **SALE)], "undated"),
    (1900, 1930, [ev(1, 1920, 1925)], "out_of_scope"),
    (1940, 1950, [ev(1, 1941, 1941)], "out_of_scope"),
    (1900, 1940, [ev(1, 1920, 1925)], "out_of_scope"),
    (None, 1950, [ev(1, 1920, 1925)], "out_of_scope"),
])
def test_war_gap(made, acquired, events, want):
    result = war_gap(subject=row(made_year=made, acquisition_year=acquired), groups={"events": events},
                     settings=GAP)
    assert out(result, "war_gap") == want


def test_holders_only_firm_spans_of_different_parties():
    a = row("a", sequence=1, party_name="Anna Weber", party_role="owner", start_year=1920, end_year=1940,
            date_qualifier="exact", uncertain=False)
    b = row("b", sequence=2, party_name="Karl Braun", party_role="owner", start_year=1930, end_year=1950,
            date_qualifier="exact", uncertain=False)
    subject = row()
    assert out(holders(subject=subject, groups={"events": [a, b]}, settings={"min_years": "3"}),
               "holders") == "overlap"
    family = dict(b, a_party_name="Fritz Weber")
    assert out(holders(subject=subject, groups={"events": [a, family]}, settings={"min_years": "3"}),
               "holders") == "clear"
    loose = dict(b, a_date_qualifier="by")
    assert out(holders(subject=subject, groups={"events": [a, loose]}, settings={"min_years": "3"}),
               "holders") == "clear"
    unsure = dict(b, a_uncertain=True)
    assert out(holders(subject=subject, groups={"events": [a, unsure]}, settings={"min_years": "3"}),
               "holders") == "clear"


def test_ledger_dates():
    entry = row(entry_year=1910, sale_year=1912)
    settings = {"slack_years": "2"}

    def dates(step, subject=entry):
        return out(ledger_dates(subject=subject, groups={"events": [step]}, settings=settings), "dates")

    def step(year, qualifier):
        return row("e", sequence=1, start_year=year, end_year=year, names_dealer=True, date_qualifier=qualifier)

    assert dates(step(1920, "exact")) == "outside"
    assert dates(step(1914, "exact")) == "inside"
    # "By" and "before" bound a step from above, "after" from below.
    assert dates(step(1920, "by")) == "inside"
    assert dates(step(1920, "before")) == "inside"
    assert dates(step(1900, "by")) == "outside"
    assert dates(step(1900, "after")) == "inside"
    assert dates(step(1920, "after")) == "outside"
    # With no entry year, a step before the sale fits.
    assert dates(step(1952, "year"), row(entry_year=None, sale_year=1957)) == "inside"
    other = row("e", sequence=1, start_year=1920, end_year=1920, names_dealer=False)
    assert ledger_dates(subject=entry, groups={"events": [other]}, settings=settings) is None


def test_ledger_price():
    entry = row(price_amount="70000", price_currency="dollars", purchase_amount="5000", purchase_currency="francs")
    told = row("e", names_dealer=True, text_verbatim="sold by Knoedler for $7,000 to him")
    assert out(ledger_price(subject=entry, groups={"events": [told]}, settings={"max_ratio": "1.5"}),
               "price") == "differs"
    same = row("e", names_dealer=True, text_verbatim="sold by Knoedler for $70,000")
    assert out(ledger_price(subject=entry, groups={"events": [same]}, settings={"max_ratio": "1.5"}),
               "price") == "fits"
    francs = row(price_amount="10", price_currency="francs")
    assert ledger_price(subject=francs, groups={"events": [told]}, settings={"max_ratio": "1.5"}) is None


def numbers(*found, stated=()):
    read = [row(f"r{i}", number=n, names_depot=depot) for i, (n, depot) in enumerate(found)]
    return mnr_number(subject=row(ref="MNR00001"), settings={},
                      groups={"numbers": read, "stated": [row(f"s{i}", number_verbatim=n)
                                                          for i, n in enumerate(stated)]})


def test_mnr_number_agrees_on_a_depot_number_first():
    assert out(numbers(("4337", True), stated=["4337"]), "number") == "agrees"
    assert out(numbers(("2225", False), ("1758", True), stated=["1758"]), "number") == "agrees"
    assert out(numbers(("70", False), stated=["70"]), "number") == "agrees"
    # A Linz number that happens to fit does not outweigh the depot number.
    assert out(numbers(("1758", True), ("2225", False), stated=["2225"]), "number") == "disagrees"
    # Two depot numbers in one notice, and Wikidata states one of them.
    assert out(numbers(("4515", True), ("11140/1", True), stated=["11140/1"]), "number") == "agrees"
    assert out(numbers(("9043", True), stated=["3529", "9043"]), "number") == "agrees"
    assert numbers(("9043", True), stated=["9043"])["depends_on"] == ["r0", "s0"]


def test_mnr_number_reads_sub_numbers_and_leading_zeros():
    assert out(numbers(("11140", True), stated=["11140/1"]), "number") == "agrees"
    assert out(numbers(("218/12", True), stated=["218"]), "number") == "agrees"
    assert out(numbers(("0441", True), stated=["441"]), "number") == "agrees"
    assert out(numbers(("218/12", True), stated=["218/12"]), "number") == "agrees"
    assert out(numbers(("218/12", True), stated=["218/3"]), "number") == "disagrees"
    assert out(numbers(("218", True), stated=["2180"]), "number") == "disagrees"
    assert out(numbers(("41600", True), stated=["41 600"]), "number") == "agrees"


def test_mnr_number_never_finds_absence():
    assert numbers(stated=["4337"]) is None
    assert numbers(("4337", True), stated=[]) is None
    assert numbers(stated=[]) is None


def test_mnr_number_disagrees_only_on_one_depot_number():
    told = numbers(("1758", True), ("2225", False), stated=["769"])
    assert out(told, "number") == "disagrees" and out(told, "detail") == "notice 1758; Wikidata 769"
    assert told["depends_on"] == ["r0", "s0"]
    # A Linz or dealer number, from a sentence that is not about the depot, says nothing.
    assert numbers(("2250", False), stated=["4515"]) is None
    assert numbers(("2250", False), ("443", False), stated=["45180"]) is None
    assert out(numbers(("1", True), ("2", True), stated=["3"]), "number") == "several"
    # One number in two spellings is still one number.
    assert out(numbers(("1758", True), ("1758/2", True), stated=["769"]), "number") == "disagrees"
    assert out(numbers(("0247", True), ("247", True), stated=["769"]), "number") == "disagrees"
