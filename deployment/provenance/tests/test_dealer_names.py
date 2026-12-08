"""The name list, its reader, the dealer-named check, the owner index and the confiscation list."""
import collections

import pytest
import yaml

from tests import _paths  # noqa: F401

from okg.substrate.library.sources.document_versions import DocumentValue, DocumentVersion  # noqa: E402
from provenance_checks.dealer_named import dealer_named  # noqa: E402
from provenance_sources import confiscation_list, dealer_names, owner_index, ownership, records  # noqa: E402

LIST = """
source: ALIU Final Report
entries:
- {id: a1, name: "Fischer, Theodor", surname: Fischer, forenames: [Theodor], cities: [Lucerne],
   firms: [Galerie Fischer], role: dealer, section: C, pages: "128-137"}
- {id: a2, name: "Haberstock, Karl", surname: Haberstock, forenames: [Karl], cities: [Berlin], role: dealer,
   section: A, pages: "17-85"}
- {id: a3, name: "Boehler, Julius Jr", surname: Boehler, forenames: [Julius], cities: [Munich],
   role: dealer, section: A, pages: "17-85"}
- {id: a4, name: "de Boer, Pitt", surname: de Boer, forenames: [Pitt], cities: [Amsterdam], variants: [Pieter de Boer, P. de Boer],
   role: dealer, section: D, pages: "138-152"}
- {id: a5, name: "Meyer", surname: Meyer, cities: [Munich], role: dealer, section: A, pages: "17-85",
   uncertain: no forename, city_counts: false}
- {id: a6, name: "Dietrich, Frau Maria Almas", surname: Dietrich, forenames: [Maria, Almas], cities: [Munich],
   variants: [Maria Almas-Dietrich], role: dealer, section: A, pages: "17-85"}
- {id: a8, name: "Paech, Walter", surname: Paech, forenames: [Walter], role: dealer, section: D, pages: "138-152"}
- {id: a9, name: "Grosse, Dr R", surname: Grosse, forenames: [R], role: dealer, section: A, pages: "17-85"}
- {id: a10, name: "Dik, Jan Sr", surname: Dik, forenames: [Jan], cities: [Amsterdam], role: dealer, section: D, pages: "138-152"}
- {id: a11, name: "Cramer, Gustav", surname: Cramer, forenames: [Gustav], cities: [Berlin, Hague], role: dealer, section: D,
   pages: "138-152", persecuted: true}
- {id: a12, name: "Vatchnadze, Princess Therese", surname: Vatchnadze, forenames: [Therese], cities: [Paris], role: seller,
   section: B, pages: "86-127", persecuted: true}
- {id: a13, name: "Goldschmidt, Arthur", surname: Goldschmidt, forenames: [Arthur], cities: [Cannes], role: dealer, section: B,
   pages: "86-127", persecuted: true}
- {id: a14, name: "Mensing", surname: Mensing, cities: [Amsterdam], role: auction house, section: D, pages: "138-152",
   uncertain: no forename in the entry}
- {id: a15, name: "Meller, Prof Dr Simon", surname: Meller, forenames: [Simon], cities: [Paris], role: dealer, section: B,
   pages: "86-127"}
- {id: a16, name: "Bellini, Luigi", surname: Bellini, forenames: [Luigi], cities: [Florence], role: dealer, section: E,
   pages: "153-170"}
- {id: a17, name: "Muehlmann, Dienststelle", surname: Muehlmann, forenames: [Dienststelle], cities: [Hague], role: seller,
   section: D, pages: "138-152"}
- {id: a18, name: "Lange, Hans W", surname: Lange, forenames: [Hans, W], cities: [Berlin], variants: [H.W. Lange], role: dealer,
   section: A, pages: "17-85"}
- {id: a19, name: "Blanc, Pierre", surname: Blanc, forenames: [Pierre], cities: [Paris], role: dealer, section: B, pages: "86-127"}
- {id: a21, name: "Contini-Bonacossi, Count Alessandro", surname: Contini-Bonacossi, forenames: [Alessandro], cities: [Florence],
   variants: [Contini Bonacossi], role: dealer, section: E, pages: "153-170"}
- {id: a7, name: "Durand-Ruel", surname: Durand-Ruel, role: dealer, section: B, pages: "86-127", match: false,
   held_back: rests only on Schenker shipping papers}
"""


@pytest.fixture(scope="module")
def matcher():
    entries, held = dealer_names.load(LIST.encode())
    assert [h["id"] for h in held] == ["a7"]
    return dealer_names.Matcher(entries)


def one(matcher, text, year=None):
    found = matcher.in_text(text, "step 1", year, "step date")
    assert len(found) == 1, found
    return found[0]


@pytest.mark.parametrize("text,basis", [
    ("Karl Haberstock, Berlin, 1941", "forename"), ("K. Haberstock sold it", "initial"),
    ("sold by Haberstock, Karl, in 1938", "forename"), ("Haberstock, Berlin", "city"),
    ("(Theodor Fischer, Lucerne)", "forename"), ("Fischer, Luzern, 1939", "city"), ("Galerie Fischer, 1939", "firm"),
    ("sale, Fischer in Lucerne", "city"), ("Julius Böhler, Munich", "forename"), ("Julius Boehler", "forename"),
    ("Julius Bohler", "forename"), ("Böhler, München", "city"), ("Pitt de Boer, Amsterdam", "forename"),
    ("Maria Almas-Dietrich", "firm"), ("Frau Maria Dietrich, Munich", "forename"),
    ("par l'intermédiaire d'Theodor Fischer", "forename"), ("Galerie Karl Haberstock", "forename")])
def test_support_counts(matcher, text, basis):
    assert one(matcher, text).basis == basis


@pytest.mark.parametrize("text", ["Fischer", "Mr. Fischer sold it", "Haberstock", "Dr. Fischer of Zurich",
                                  "Galerie Fischer Bernard", "Richard A. Manoogian, Grosse Point"])
def test_a_surname_alone_is_weak(matcher, text):
    assert one(matcher, text).basis == "surname_only"


@pytest.mark.parametrize("text", ["Ludwig Fischer, Lucerne", "Paul Fischer", "H. Fischer, Lucerne", "Almas Dietrich",
                                  "Walter Pach"])
def test_another_forename_rules_the_entry_out(matcher, text):
    assert matcher.in_text(text, "step 1") == []


def strong(matcher, text, name_id):
    return [m for m in matcher.in_text(text, "step 1") if m.name_id == name_id and m.basis != "surname_only"]


@pytest.mark.parametrize("name_id,text", [
    # as the records have them: museum:rijks:20028763, notice:MNR00235, ledger:K-24993 twice, museum:rijks:20026696, museum:rijks:20026385
    ("a11", "from the dealer H.M. Cramer, The Hague, fl. 4,000, with SK-A-4154, to the museum, 1968"),
    ("a12", "Il est acheté au prince Vatchnadze, Paris, le 3 mars 1943 par Maria Almas Dietrich (n° 0647) pour 40 000 F"),
    ("a13", "A.B.H. Goldschmidt"), ("a13", "GOLDSCHMIDT, A.B.H."),
    ("a4", "sale S.M. de Boer (†, Amsterdam), Amsterdam (J. de Vries et al.), 15 April 1840, no. 66"),
    ("a4", "from the dealer M.L. de Boer, Amsterdam, fl. 1,800, to the museum, 1955")])
def test_the_rows_found_on_live_data_name_no_one(matcher, name_id, text):
    assert strong(matcher, text, name_id) == []


def test_the_prince_loses_the_princess_and_the_record_keeps_its_dealer(matcher):
    found = matcher.in_text("Il est acheté au prince Vatchnadze, Paris, le 3 mars 1943 par Maria Almas Dietrich", "Historique")
    assert [(m.name_id, m.persecuted) for m in found] == [("a6", False)]


@pytest.mark.parametrize("text", ["la princesse Vatchnadze, Paris", "Princess Vatchnadze, Paris", "Princess Therese Vatchnadze"])
def test_the_princess_is_still_found(matcher, text):
    assert strong(matcher, text, "a12")


def test_a_woman_keeps_her_title_in_the_words_of_the_record():
    """As the cards write her, "Mej. J. Denijs, Amsterdam": the title is no other name."""
    entries, _ = dealer_names.load(LIST.encode() + b"- {id: a20, name: 'Denijs, Frl J', surname: Denijs, forenames: [J], cities: [Amsterdam], "
                                                  b"role: agent, section: D, pages: '138-152'}\n")
    assert one(dealer_names.Matcher(entries), "Mej. J. Denijs, Amsterdam").basis == "initial"
    assert one(dealer_names.Matcher(entries), "Princesse Vatchnadze, Paris").basis == "city"


@pytest.mark.parametrize("text", ["Baroness Vatchnadze, Paris", "Veuve Vatchnadze, Paris", "Fräulein Vatchnadze, Paris"])
def test_a_woman_of_another_rank_or_state_is_not_the_princess(matcher, text):
    assert strong(matcher, text, "a12") == []


@pytest.mark.parametrize("name_id,text", [
    ("a4", "M. and Mme Pieter de Boer, Amsterdam"), ("a11", "Mr. and Mrs. Gustav Cramer"), ("a11", "M. et Mme Gustav Cramer"),
    ("a11", "Mr & Mrs Gustav Cramer"), ("a11", "Herr und Frau Gustav Cramer")])
def test_a_couple_names_the_husband_by_his_forename(matcher, name_id, text):
    assert strong(matcher, text, name_id)


@pytest.mark.parametrize("text", ["Mr. and Mrs. Cramer, The Hague", "Madame et Mme Cramer, La Haye", "M. and Miss Cramer, Berlin"])
def test_a_couple_with_no_forename_says_nothing_of_him(matcher, text):
    assert strong(matcher, text, "a11") == []


def test_monsieur_before_a_full_forename_is_no_initial(matcher):
    assert one(matcher, "M. Gustav Cramer").basis == "forename"
    assert one(matcher, "M. Pieter de Boer").basis == "firm"
    assert strong(matcher, "M. Hans Cramer, Berlin", "a11") == []


def test_a_man_with_life_dates_before_the_war_is_not_the_wartime_mensing(matcher):
    """A.W.M. Mensing died in 1936, as the Rijksmuseum's own step says, and the report's Mensing dealt with
    Posse, Miedl and the Dienststelle Muehlmann. The report gives no initials, so the list must not."""
    assert matcher.in_text("sale, A.W.M. Mensing(1866-1936, Amsterdam), Amsterdam (F. Muller), 17 November 1936", "step 1") == []
    assert one(matcher, "Mensing, Amsterdam").basis == "city"
    rows = yaml.safe_load(dealer_names.NAMES_PATH.read_bytes())["entries"]
    assert not next(r for r in rows if r["name"] == "Mensing").get("forenames")


@pytest.mark.parametrize("name_id,text", [
    ("a2", "L. Haberstock, Berlin"), ("a2", "D. Haberstock, Berlin"), ("a2", "L.Haberstock, Berlin"), ("a2", "A.M. Haberstock, Berlin"),
    ("a2", "M.A. Haberstock, Berlin"), ("a2", "K.L. Haberstock"), ("a2", "J.-K. Haberstock"), ("a2", "Karl Otto Haberstock"),
    ("a2", "Haberstock, K.L."), ("a2", "Haberstock, Karl Otto"), ("a2", "Haberstock, M., Berlin"), ("a2", "Haberstock, L., Berlin"),
    ("a2", "Haberstock (L.), Berlin"), ("a2", "Haberstock M., Berlin"), ("a2", "H. von Haberstock, Berlin"),
    ("a2", "H. van der Haberstock, Berlin"), ("a2", "H. de la Haberstock, Berlin"), ("a2", "H. v. Haberstock, Berlin"),
    ("a2", "H. di Haberstock, Berlin"), ("a2", "H. ter Haberstock, Berlin"), ("a2", "a. Haberstock, Berlin"), ("a2", "i.Haberstock, Berlin"),
    ("a2", "a . Haberstock, Berlin"), ("a2", "H. v.d. Haberstock, Berlin"), ("a2", "H. d. Haberstock, Berlin"), ("a2", "H. op den Haberstock, Berlin"),
    ("a2", "H. dalla Haberstock, Berlin"), ("a2", "H. degli Haberstock, Berlin"), ("a2", "H. dos Haberstock, Berlin"),
    ("a4", "J.P. de Boer, Amsterdam"), ("a18", "A.H.W. Lange, Berlin"), ("a18", "Hans N.Lange, Berlin"), ("a18", "Hans V.Lange"),
    ("a2", "Haberstock, Karl Otto Paul"), ("a2", "Haberstock, K. Otto, Berlin")])
def test_a_stated_initial_or_name_the_entry_lacks_rules_it_out(matcher, name_id, text):
    assert strong(matcher, text, name_id) == []


@pytest.mark.parametrize("text,basis", [
    ("Haberstock, Karl, Otto", "forename"), ("Haberstock, Karl et Fils", "forename"), ("Haberstock, Karl Galerie", "forename"),
    ("Haberstock, Karl Berlin", "forename"), ("Haberstock, Karl dealer", "forename"), ("Hofer, Walter Andreas", "forename")])
def test_the_reading_after_a_forename_stops_where_the_name_does(matcher, text, basis):
    entries, _ = dealer_names.load(LIST.encode() + b"- {id: a20, name: 'Hofer, Walter Andreas', surname: Hofer, forenames: [Walter, Andreas], "
                                                  b"role: agent, section: A, pages: '17-85'}\n")
    assert one(dealer_names.Matcher(entries), text).basis == basis


def test_the_reading_after_a_forename_goes_no_further_than_its_reach():
    entries, _ = dealer_names.load(LIST.encode() + b"- {id: a20, name: 'Hofer, Walter Andreas', surname: Hofer, forenames: [Walter, Andreas], "
                                                  b"role: agent, section: A, pages: '17-85'}\n")
    near = dealer_names.Matcher(entries)
    assert strong(near, "Hofer, Walter Andreas Otto", "a20") == []
    assert strong(near, "Hofer, Walter Andreas Walter Otto", "a20")


@pytest.mark.parametrize("text", ["H., von Haberstock, Berlin", "H, von Haberstock, Berlin"])
def test_a_letter_in_another_clause_is_no_initial_of_the_name(matcher, text):
    assert one(matcher, text).basis == "city"


def test_an_initial_beside_a_variant_rules_it_out_and_beside_a_firm_does_not(matcher):
    assert strong(matcher, "Contini Bonacossi, B., Florence", "a21") == []
    assert strong(matcher, "Contini Bonacossi, A., Florence", "a21")
    assert one(matcher, "V. Galerie Fischer, 1939").basis == "firm"


def test_a_german_word_written_short_is_no_initial(matcher):
    assert one(matcher, "v. Haberstock, Berlin").basis == "city"
    assert one(matcher, "u. Haberstock, Berlin").basis == "city"
    assert one(matcher, "à Haberstock, Berlin").basis == "city"
    assert one(matcher, "Posse u.a. Haberstock, Berlin").basis == "city"
    assert one(matcher, "Gemälde u. a. Haberstock, Berlin").basis == "city"


def test_a_letter_with_no_capital_supports_nothing_next_to_the_surname_only(matcher):
    assert one(matcher, "durch a. Haberstock, Berlin").basis == "surname_only"
    assert one(matcher, "a. Karl Haberstock, Berlin").basis == "forename"
    assert one(matcher, "s. K. Haberstock, Berlin").basis == "initial"


@pytest.mark.parametrize("name_id,text", [
    ("a11", "Mme Cramer, La Haye"), ("a11", "Frau Cramer, Berlin"), ("a11", "Mrs. Gustav Cramer"), ("a11", "Cramer Mme, La Haye"),
    ("a11", "Mevr. Cramer, Den Haag"), ("a11", "la veuve Cramer, La Haye"), ("a11", "mevrouw Cramer, Den Haag"), ("a11", "Mej. Cramer, Den Haag"),
    ("a11", "Mme de Cramer, La Haye"), ("a11", "Frau von Cramer, Berlin"), ("a13", "Gräfin Goldschmidt, Cannes"), ("a13", "Fürstin Goldschmidt, Cannes"),
    ("a13", "Fräulein Goldschmidt, Cannes"), ("a13", "Grafin Goldschmidt, Cannes"), ("a4", "Mme P. de Boer"), ("a4", "Mme Pieter de Boer"),
    ("a6", "Mr. Dietrich, Munich"), ("a6", "Herr Dietrich, Munich"), ("a6", "Mr. Maria Almas-Dietrich"), ("a12", "Vatchnadze (prince), Paris"),
    ("a12", "le prince de Vatchnadze, Paris"), ("a12", "le duc Vatchnadze, Paris"), ("a12", "Fürst Vatchnadze, Paris"),
    ("a11", "Frau Dr. Cramer, Berlin"), ("a11", "Frau Prof. Cramer, Berlin"), ("a11", "Wed. Cramer, Den Haag"), ("a11", "Wwe. Cramer, Berlin"),
    ("a11", "Vve. Cramer, La Haye"), ("a11", "Fru Cramer, Berlin"), ("a11", "gravin Cramer, Berlin"), ("a11", "juffrouw Cramer, Den Haag"),
    ("a4", "veuve de Pieter de Boer"), ("a4", "Frau von Pieter de Boer")])
def test_a_title_of_the_other_sex_rules_the_entry_out(matcher, name_id, text):
    assert strong(matcher, text, name_id) == []


def test_a_title_that_fits_still_counts(matcher):
    assert strong(matcher, "Frau Dr. Dietrich, Munich", "a6")
    assert strong(matcher, "Dr. Haberstock, Berlin", "a2")


@pytest.mark.parametrize("text,name_id", [("M. Cramer, The Hague", "a11"), ("chez M. Meller, Paris", "a15"), ("M. Dietrich sold it", "a6")])
def test_a_lone_m_proves_nothing(matcher, text, name_id):
    assert strong(matcher, text, name_id) == []


@pytest.mark.parametrize("text,basis,matched", [
    ("from the dealer L. Bellini, Florence, 1933", "initial", "L. Bellini"), ("L. Bellini", "initial", "L. Bellini"),
    ("bought 1943 by Gallery M. Dietrich, München", "city", "Dietrich"), ("Maria A. Dietrich", "forename", "Maria A. Dietrich"),
    ("M.A. Dietrich", "initial", "M.A. Dietrich")])
def test_an_initial_the_entry_has_still_counts(matcher, text, basis, matched):
    found = one(matcher, text)
    assert (found.basis, found.matched_text) == (basis, matched)


@pytest.mark.parametrize("text", ["G. Cramer, The Hague", "Gustav Cramer", "Cramer, Gustav", "Cramer, G., The Hague", "Cramer, The Hague"])
def test_a_name_that_agrees_is_kept(matcher, text):
    assert strong(matcher, text, "a11")


def test_an_elided_article_is_no_initial(matcher):
    assert one(matcher, "la correspondance d'Haberstock, Berlin").basis == "city"
    assert one(matcher, "D'Haberstock, Berlin").basis == "city"


def test_a_word_that_is_not_a_forename_after_a_comma_supports_nothing(matcher):
    assert one(matcher, "Goldschmidt, à Nice").basis == "surname_only"
    assert one(matcher, "dans Blanc (1883, p. 8)").basis == "surname_only"


def test_a_german_noun_before_von_is_left_as_it_was(matcher):
    assert one(matcher, "Lt. Kleiner Kartei von Fischer, Luzern").basis == "city"
    assert one(matcher, "durch Almas von Fischer, Luzern").basis == "city"


#: The ways a record states an initial beside a surname: x is the letter under test and another letter of the
#: alphabet is y; {tail} is the entry's first city, when it has one. {first} is a letter that does open the entry's name.
STATED = ("{x}. {surname}{tail}", "{x} {surname}{tail}", "{x}.{y}. {surname}{tail}", "{y}.{x}. {surname}{tail}", "{x}.-{y}. {surname}{tail}",
          "{surname}, {x}.{tail}", "{surname}, {x}.{y}.{tail}", "{surname} ({x}.){tail}", "{x}. von {surname}{tail}", "{x}. de {surname}{tail}",
          "{x}. van der {surname}{tail}", "{x}. v. {surname}{tail}", "{x}. di {surname}{tail}")
MIXED = ("{first}.{x}. {surname}{tail}", "{x}.{first}. {surname}{tail}", "{first}.{y}.{x}. {surname}{tail}", "{surname}, {first}.{x}.{tail}", "{surname}, {first}.{x}.{y}.{tail}")


def test_no_entry_on_the_real_list_takes_a_stated_initial_it_lacks():
    """The rule, for every entry on the real list and every letter of the alphabet, alone and mixed with a
    letter that fits, as A.B.H. Goldschmidt mixes. No listed name may gain a match, above all a persecuted
    note, from a city or a surname beside another name."""
    entries, _ = dealer_names.load(dealer_names.NAMES_PATH.read_bytes())
    matcher = dealer_names.Matcher(entries)
    checked = persecuted = 0
    for entry in entries:
        if not entry.city_counts or entry.surname in entry.phrases and entry.surname not in entry.variants:
            continue  # the second is a firm, which counts on its own: Josse Bernheim-Jeune is the firm's
        surname = " ".join(w.capitalize() for w in entry.surname)
        tail = f", {entry.cities[0].capitalize()}" if entry.cities else ""
        first = entry.forenames[0][0].upper() if entry.forenames else ""
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            if matcher._fits(letter.lower(), entry):
                continue
            other = next(y for y in "QXZ" if y != letter and not matcher._fits(y.lower(), entry))
            for form in STATED + (MIXED if first else ()):
                if entry.surname in entry.variants and (form.startswith(("{surname}", "{x}. v", "{x}. d")) or letter == "M"):
                    continue  # a surname that is also a variant counts on its own, and M. before it is Monsieur
                text = form.format(x=letter, y=other, first=first, surname=surname, tail=tail)
                found = [m for m in matcher.in_text(text, "step 1") if m.name_id == entry.id and m.basis != "surname_only"]
                assert found == [], (text, entry.name)
                checked += 1
                persecuted += entry.persecuted
    assert checked > 50000 and persecuted > 5000


def test_every_entry_with_a_forename_is_still_found_by_it():
    entries, _ = dealer_names.load(dealer_names.NAMES_PATH.read_bytes())
    matcher = dealer_names.Matcher(entries)
    for entry in entries:
        if not entry.forenames or len(entry.forenames[0]) < 2 or entry.forenames[0] in dealer_names._TITLES:
            continue
        surname = " ".join(w.capitalize() for w in entry.surname)
        text = f"{entry.forenames[0].capitalize()} {surname}"
        assert any(m.name_id == entry.id and m.basis != "surname_only" for m in matcher.in_text(text, "step 1")), text


def test_the_reviewed_boehmer_rows_are_kept_by_a_variant():
    entries, _ = dealer_names.load(dealer_names.NAMES_PATH.read_bytes())
    matcher = dealer_names.Matcher(entries)
    for text in ("On consignment to Bernhard A. Boehmer, Güstrow, Germany, 1941", "Bernhard A. .Böhmer, Gustrow Hans Heidelberg"):
        assert [m.basis for m in matcher.in_text(text, "step 1") if m.listed_name == "Boehmer, Bernhard"] == ["firm"]


def test_a_common_surname_gets_nothing_from_a_city(matcher):
    assert one(matcher, "Meyer, Munich").basis == "surname_only"


def test_a_name_between_the_surname_and_the_city_breaks_the_link(matcher):
    assert one(matcher, "Fischer Manzi, Lucerne").basis == "surname_only"


def test_a_generation_that_differs_rules_the_entry_out(matcher):
    assert matcher.in_text("J. Dik jr., Amsterdam", "step 1") == []
    assert one(matcher, "J. Dik sr., Amsterdam").basis == "initial"


def test_matched_text_starts_at_the_name(matcher):
    assert one(matcher, "vendu par Karl Haberstock").matched_text == "Karl Haberstock"


def test_a_lower_case_word_is_no_surname(matcher):
    assert matcher.in_text("the fischer boats", "step 1") == []


def test_held_back_entries_never_match(matcher):
    assert matcher.in_text("Durand-Ruel, Paris, 1941", "step 1") == []


def test_the_sentence_and_date_are_kept(matcher):
    found = one(matcher, "It stayed in Paris. Sold to Karl Haberstock, Berlin, in 1941. Later in London, 1950.")
    assert found.sentence == "Sold to Karl Haberstock, Berlin, in 1941"
    assert (found.year, found.year_basis, found.period) == (1941, "sentence", "1933-1945")
    assert found.citation == "ALIU Final Report, A, pp. 17-85"


def test_a_date_can_come_from_the_record_and_can_be_absent(matcher):
    assert one(matcher, "Karl Haberstock", 1925).period == "before 1933"
    assert one(matcher, "Karl Haberstock", 1925).year_basis == "step date"
    assert one(matcher, "Karl Haberstock").period == "unknown"
    assert one(matcher, "Karl Haberstock", 1950).period == "after 1945"


def test_the_stronger_support_wins_in_a_sentence(matcher):
    assert one(matcher, "Haberstock sold it to Karl Haberstock").basis == "forename"


def test_life_dates_prices_and_numbers_are_not_years(matcher):
    assert one(matcher, "Karl Haberstock (1874-1956), Berlin, 1941").year == 1941
    assert one(matcher, "Karl Haberstock [1874-1956], Berlin").year is None
    assert one(matcher, "Karl Haberstock, Berlin, no. 1841").year is None
    assert one(matcher, "Karl Haberstock (1866-1936, Amsterdam)").year is None
    assert one(matcher, "Karl Haberstock, Milano 1941").year == 1941
    assert one(matcher, "sold by Karl Haberstock for 1500 RM").year is None
    assert one(matcher, "Karl Haberstock, Berlin, 1941", 1938).year == 1938


def test_an_abbreviated_forename_does_not_end_a_sentence(matcher):
    assert matcher.in_text("Wilh. Fischer, Lucerne", "step 1") == []


def test_a_lower_case_place_word_is_no_city(matcher):
    assert one(matcher, "Fischer in lucerne").basis == "surname_only"


def test_a_long_sentence_keeps_the_match(matcher):
    assert "Karl Haberstock" in matcher.in_text("x " * 500 + "Karl Haberstock", "step 1")[0].sentence


def test_the_persecuted_mark_reaches_the_detail():
    strong = [row("m1", basis="firm", matched_text="Goudstikker firm", period="1933-1945", name_id="a", persecuted=True)]
    out = dealer_named(subject=row(has_text=True), groups={"mentions": strong}, settings={})
    assert "see what the report's entry records" in out["outputs"]["detail"]
    assert "records persecution" not in out["outputs"]["detail"]


@pytest.mark.parametrize("bad", [
    "source: x\nentries:\n- {id: a, name: b, surname: c, role: d, section: e}\n",
    "source: x\nentries:\n- {id: a, name: b, surname: c, role: d, section: e, pages: '1'}\n"
    "- {id: a, name: b, surname: c, role: d, section: e, pages: '1'}\n",
    "source: x\nentries:\n- {id: a, name: b, surname: c, role: d, section: e, pages: '1', match: false}\n"])
def test_a_row_with_no_citation_or_reason_is_refused(bad):
    with pytest.raises(ValueError):
        dealer_names.load(bad.encode())


def test_the_real_list_is_cited_throughout():
    data = dealer_names.NAMES_PATH.read_bytes()
    entries, held = dealer_names.load(data)
    rows = yaml.safe_load(data)["entries"]
    assert len(entries) + len(held) == len(rows) > 300
    assert all(e.citation.startswith("ALIU Final Report, 1 May 1946, Part V") for e in entries)
    assert all(r["pages"] and r["section"] for r in rows)
    held_names = {h["surname"] for h in held}
    assert {"Durand-Ruel", "Bignou"} <= held_names or "Durand-Ruel" in held_names


def row(id_="m1", **attrs):
    return {"id": id_, **{f"a_{k}": v for k, v in attrs.items()}}


def test_named_rests_only_on_supported_mentions():
    subject = row(has_text=True)
    weak = [row(basis="surname_only", matched_text="Fischer", period="unknown")]
    strong = [row("m2", basis="forename", matched_text="Karl Haberstock", period="1933-1945", name_id="a2"),
              row("m3", basis="city", matched_text="Fischer", period="before 1933", name_id="a1")]
    out = dealer_named(subject=subject, groups={"mentions": weak}, settings={})
    assert out["outputs"] == {"dealer": "not_named", "detail": "1 on a surname alone"}
    out = dealer_named(subject=subject, groups={"mentions": [*weak, *strong]}, settings={})
    assert out["outputs"]["dealer"] == "named"
    assert out["depends_on"] == ["m2", "m3"]
    assert "Karl Haberstock (1933-1945)" in out["outputs"]["detail"]
    assert dealer_named(subject=subject, groups={"mentions": []}, settings={})["outputs"]["detail"] is None


def test_no_text_cannot_be_checked():
    assert dealer_named(subject=row(has_text=False), groups={"mentions": []}, settings={}) is None


def test_the_outcome_words_say_it_is_a_lead():
    pack = yaml.safe_load((_paths.ROOT / "packs" / "wartime_provenance.yaml").read_text(encoding="utf-8"))
    check = next(c for c in pack["checks"] if c["key"] == "dealer-named")
    reasons = [d["reason"] for d in check["spec"]["decide"]]
    assert "a lead for a researcher, not evidence of wrongdoing or looting" in reasons[0]
    assert "does not clear the record" in reasons[1]
    assert "no ownership text" in reasons[2]


CARD = {"naid": 1, "series": "munich_accessions", "subject_verbatim": "Skating", "associated_name_verbatim": "Van der Neer",
        "images": [{"extracted_text": "Subject:\nAuthor:\nSkating\nPresumed Owner:\nVan der Neer\nFrance\nMeasurements:\n"
                                      "Material:\nRothschild\nL\n67 X 105\noil on canvas\nid.acc. to ERR records\nInv. No.\n"},
                   {"extracted_text": "Arrival Date\nHistory and Ownership:\nbought through Karl Haberstock\n"
                                      "Condition and Repair Record:\nLocation:\n"}]}


def test_a_card_gives_its_two_fields_without_labels_or_catalogued_values():
    found = {(s.found_in, s.text) for s in ownership.card_fields(CARD)}
    assert found == {("History and Ownership", "bought through Karl Haberstock"), ("Presumed Owner", "Rothschild")}


def test_a_card_with_no_field_has_no_text():
    assert ownership.card_fields({"naid": 2, "images": [{"extracted_text": "Claim No."}]}) == []


def test_only_the_series_with_these_fields_are_read():
    counts = collections.Counter()
    assert list(ownership.card_records([{"naid": 3, "series": "munich_photos"}], counts)) == []
    assert counts["ownership_cards_other_series"] == 1


def test_a_ledger_gives_each_party_with_its_date():
    attrs = {"seller_names": ["Karl Haberstock"], "seller_locations": ["Berlin"], "buyer_names": ["L.M. Palmer"],
             "buyer_authority_names": ["Palmer, Lowell M."], "entry_date_year": "1938", "sale_date_year": "1941",
             "artist_names": ["Tamburini"], "dealer": "M. Knoedler & Co."}
    segments = ownership.ledger_segments(attrs)
    assert [(s.text, s.year, s.role) for s in segments] == [
        ("Karl Haberstock, Berlin", 1938, "seller"), ("L.M. Palmer", 1941, "buyer"),
        ("Palmer, Lowell M.", 1941, "buyer")]


def museum(*steps, entity="museum:aic:7", title="A painting"):
    values = [DocumentValue(key="p", name="museum_painting", payload={"title": title})]
    values += [DocumentValue(key=f"e{i}", name="ownership_event", payload={"sequence": i, **s}) for i, s in enumerate(steps)]
    return DocumentVersion(entity=entity, family="f", version="f", issued_at="2026-01-01T00:00:00Z", doc_kind="museum_painting",
                           title=title, values=values)


def test_museum_steps_and_a_painting_with_none():
    version = museum({"text_verbatim": "Karl Haberstock, Berlin", "start_year": 1937, "party_role": "dealer"})
    record = next(ownership.version_records([version]))
    assert (record.kind, record.ref, record.segments[0].year) == ("museum", "aic:7", 1937)
    empty = next(ownership.version_records([museum()]))
    assert empty.segments == []


def test_the_record_version_keeps_what_was_found(matcher):
    record = ownership.Record("notice", "MNR00234", [ownership.Segment("Maria Almas-Dietrich, Munich, 1942", "Historique")])
    version = ownership.record_version(record, ownership.mentions_in(record, matcher))
    assert version.entity == "ownership:notice:MNR00234"
    assert version.values[0].payload == {"record_kind": "notice", "ref": "MNR00234", "has_text": True, "text_chars": "34"}
    assert version.values[1].payload["matched_text"] == "Maria Almas-Dietrich"
    assert version.values[1].payload["pattern"] == dealer_names.PATTERN


def test_owner_rows_keep_the_written_form_and_never_merge():
    records = [ownership.Record("ledger", "K-1", [ownership.Segment("Karl Haberstock, Berlin", "ledger seller", 1938, "seller", "Karl Haberstock")]),
               ownership.Record("ledger", "K-2", [ownership.Segment("K. Haberstock", "ledger seller", 1939, "seller")]),
               ownership.Record("ledger", "K-3", [ownership.Segment("Paul Haberstock", "ledger seller", 1939, "seller")])]
    rows = [r for record in records for r in owner_index.rows_of_record(record)]
    assert [(r.written, r.form, r.ref) for r in rows] == [
        ("Karl Haberstock", "karl haberstock", "K-1"), ("K. Haberstock", "k haberstock", "K-2"),
        ("Paul Haberstock", "paul haberstock", "K-3")]
    near = owner_index.candidates({r.form: r.written for r in rows})
    assert near["karl haberstock"] == ["k haberstock"]
    assert "paul haberstock" not in near.get("karl haberstock", [])


def test_candidates_read_the_written_name():
    near = owner_index.candidates({"conzen leopold": "Conzen, Leopold", "leopold conzen": "Leopold Conzen"})
    assert near["conzen leopold"] == ["leopold conzen"]


def test_a_step_gives_a_date_only_when_it_is_one_year():
    assert ownership.step_year({"start_year": 1941, "end_year": 1941}) == 1941
    assert ownership.step_year({"start_year": 1500, "end_year": 1923}) is None


def test_owner_forms_keep_generations_and_firms_apart():
    record = ownership.Record("ledger", "K-1", [ownership.Segment("Jan Dik Jr", "ledger seller"), ownership.Segment("Jan Dik Sr", "ledger seller"),
                                                ownership.Segment("Boussod, Valadon et Cie, Paris", "ledger seller", None, "seller", "Boussod, Valadon et Cie")])
    forms = {r.form for r in owner_index.rows_of_record(record)}
    assert {"jan dik jr", "jan dik sr"} <= forms and any("valadon" in f for f in forms)


def test_owner_versions_list_candidates_and_say_nothing_was_merged():
    def lines(key):
        return [{"subtype": "stock_book_entry", "attrs": {"pi_record_no": key[-12:], "seller_names": ["Karl Haberstock"]}}] \
            if "knoedler" in key else [{"subtype": "stock_book_entry", "attrs": {"pi_record_no": "G-1", "seller_names": ["K. Haberstock"]}}] \
            if "goupil" in key else []
    versions = list(owner_index.owner_versions([], lines, collections.Counter()))
    assert [v.entity for v in versions] == ["owner:k haberstock", "owner:karl haberstock"]
    payload = versions[1].values[0].payload
    assert payload["normalised_by"] == "name-norm-1"
    assert payload["candidates"] == '["k haberstock"]'
    assert "nothing here has been merged" in payload["candidates_mean"]


@pytest.mark.parametrize("line,kept", [
    ("Rothschild", True), ("Halphen, Paris", True), ("Willy Sachs, Oberaudorf", True), ("Dr.Kieslinger,Vienna", True),
    ("Galerie für Alte Kunst", True), ("Portrait of a young lady", False), ("H 40", False), ("Gormany", False),
    ("Measurements:", False), ("Ministerpräsident", False), ("modern", False), ("11 figures", False)])
def test_a_presumed_owner_line_must_look_like_a_name(line, kept):
    assert owner_index.owner_line(line) is kept


def test_names_in_text_keep_firms_and_people():
    text = "Vendu par la Galerie Fischer à Hans Wendland, Paris, le 3 mars 1941. Le tableau passe au Louvre."
    found = list(owner_index.names_in_text(text))
    assert "Galerie Fischer" in found and "Hans Wendland" in found
    assert not any(n.startswith("Le ") for n in found)
    assert "et" not in owner_index.names_in_text("Service des Biens et Intérêts Privés")


def test_confiscation_list_reads_outside_the_war_gap_scope():
    seized = museum({"text_verbatim": "confiscated by the Gestapo, 1938", "start_year": 1938, "end_year": 1938},
                    {"text_verbatim": "sold to Mr. Smith, 1950", "start_year": 1950, "end_year": 1950})
    undated = museum({"text_verbatim": "looted by troops"}, entity="museum:nga:8")
    earlier = museum({"text_verbatim": "seized in 1799", "start_year": 1799, "end_year": 1799}, entity="museum:nga:9")
    in_a_link = museum({"text_verbatim": "Anna Weber, 1943 (https://www.google.com/search?q=anna+weber+looted)", "start_year": 1943,
                        "end_year": 1943}, entity="museum:nga:10")
    cases = list(confiscation_list.cases([seized, undated, earlier, in_a_link]))
    assert [(c.record, c.step, c.years) for c in cases] == [("aic:7", 0, "1938-1938"), ("nga:8", 0, "undated")]


def ledger_row(number, key, title, **attrs):
    return {"subtype": "stock_book_entry", "key": key, "attrs": {"pi_record_no": number, "title": title, **attrs}}


#: As K-1856 is in the Knoedler file: one number on two entries in other books, each with its own key.
SHARED = [ledger_row("K-1856", "K-1856~3c2008ae", "Morning", pi_record_no_repeated=True, stock_book_no="3", buyer_names=["S.A. Coale"]),
          ledger_row("K-1856", "K-1856~656bf2f9", "Mass. Coast", pi_record_no_repeated=True, stock_book_no="4", buyer_names=["J.L. Mitchell"]),
          ledger_row("K-2", "K-2", "Another", buyer_names=["A. Buyer"])]


def test_two_entries_under_one_number_are_both_kept_under_their_own_keys():
    assert [r.ref for r in ownership.ledger_records(SHARED)] == ["K-1856~3c2008ae", "K-1856~656bf2f9", "K-2"]
    counts = collections.Counter()
    lines = {ownership.KNOEDLER: SHARED, ownership.CARDS: []}
    made = list(ownership.ownership_versions([], lines.__getitem__, LIST.encode(), counts))
    assert [v.entity for v in made] == ["ownership:ledger:K-1856~3c2008ae", "ownership:ledger:K-1856~656bf2f9", "ownership:ledger:K-2"]
    assert len({(v.entity, v.version) for v in made}) == 3
    assert counts["ownership_record_ledger"] == 3 and counts["ownership_ledger_entries_sharing_a_number"] == 2


def test_each_entry_under_a_shared_number_keeps_its_own_owners():
    rows = [r for record in ownership.ledger_records(SHARED) for r in owner_index.rows_of_record(record)]
    assert {(r.ref, r.written) for r in rows} == {("K-1856~3c2008ae", "S.A. Coale"), ("K-1856~656bf2f9", "J.L. Mitchell"), ("K-2", "A. Buyer")}


def test_a_shared_number_with_no_key_of_its_own_stops_the_run():
    with pytest.raises(KeyError):
        ownership.ledger_ref({"attrs": {"pi_record_no": "K-1856", "pi_record_no_repeated": True}})


def test_a_citation_of_a_shared_number_takes_neither_entry_and_is_counted():
    class Files:
        @staticmethod
        def lines(path):
            return SHARED if path.endswith("knoedler.jsonl") else []

    counts = collections.Counter()
    assert set(records.ledger_entries(Files, {"K-1856", "K-2"}, counts)) == {"K-2"}
    assert counts["ledger_entries_left_out_number_repeated"] == 2
