"""Works on the provenance map: records read as one work, where each work is in a year, pictures and findings marks.

The named cases are the independent review's (round 1): Paris and the Munich collecting point's place pages (B1), MNR 5
and NGA 1937.1.98's "now" (B2), the Boudin's position after its paperwork steps (B3), MNR 222 and MNR 389's order (S1),
a city a card names as a depot (S3), one object on two cards of different series (S4) and paperwork lines (S5)."""
import collections
import csv
import io
import json
import sqlite3
import threading
import time

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from test_placemap import CARD, NOTICE, client, make
from services.verso import app as AP
from services.verso import findings as PF
from services.verso import workfilter as FL
from services.verso import placemap as PM
from services.verso import workbench as W
from services.verso import works as WK
from services.verso.edge import EdgeSettings

OPENED = {"orsay": {"year": 1986, "how": "opened", "source": "Wikidata Q23402, inception (P571) and date of official opening (P1619) 1986"},
          "louvre": {"year": 1793, "how": "opened", "source": "Wikidata Q19675"},
          "nga": {"year": 1941, "how": "opened", "source": "Wikidata Q214867, date of official opening (P1619) 1941-03-17"},
          "versailles": {"year": 1661, "how": "building", "source": "Wikidata Q2946, the palace's"},
          "walters": {"year": 1934, "how": "opened", "source": "Wikidata, the Walters Art Museum"}}
MORE_PLACES = [("orsay", "Musée d'Orsay, Paris", 48.86, 2.3265, "FR", "museum", "Q23402", None), ("grenoble", "Grenoble", 45.19, 5.72, "FR", "town", "Q1289", None),
               ("drouot", "Hôtel Drouot, Paris", 48.8727, 2.3418, "FR", "site", "Q3145483", None), ("london", "London", 51.5, -0.12, "GB", "town", "Q84", None),
               ("carinhall", "Carinhall", 52.98, 13.66, "DE", "depot", "Q222728", None), ("berchtesgaden", "Berchtesgaden", 47.63, 13.0, "DE", "town", "Q251101", None),
               ("wiesentheid", "Wiesentheid", 49.79, 10.34, "DE", "town", "Q504608", None), ("berlin", "Berlin", 52.52, 13.4, "DE", "town", "Q64", None),
               ("new-york", "New York", 40.71, -74.0, "US", "town", "Q60", None), ("pittsburgh", "Pittsburgh", 40.44, -79.99, "US", "town", "Q1342", None),
               ("washington", "Washington", 38.895, -77.036, "US", "town", "Q61", None), ("nga", "National Gallery of Art, Washington", 38.8914, -77.0199, "US", "museum", "Q214867", None),
               ("versailles", "Palace of Versailles", 48.8049, 2.1204, "FR", "museum", "Q2946", None),
               ("cleveland", "Cleveland", 41.4993, -81.6944, "US", "town", "Q37320", None), ("cleveland-museum", "Cleveland Museum of Art", 41.5089, -81.6119, "US", "museum", "Q657415", None),
               ("nimes", "Nîmes", 43.8367, 4.3601, "FR", "town", "Q42807", None),
               ("getty", "J. Paul Getty Museum, Los Angeles", 34.0780, -118.4741, "US", "museum", "Q731126", None), ("aic", "Art Institute of Chicago", 41.8796, -87.6237, "US", "museum", "Q239303", None),
               ("chicago", "Chicago", 41.85, -87.65, "US", "town", "Q1297", None), ("miami", "Miami", 25.77, -80.19, "US", "town", "Q8652", None), ("geneva", "Geneva", 46.2, 6.15, "CH", "town", "Q71", None),
               ("walters", "Walters Art Museum, Baltimore", 39.2966, -76.6163, "US", "museum", "Q210081", None), ("bordeaux", "Bordeaux", 44.84, -0.58, "FR", "town", "Q1479", None)]
BOUDIN, BCARD = "notice:MNR00188", "card:167412168"
MNR5, MNR5CARD, NGA105 = "notice:MNR00005", "card:167450310", "museum:nga:105"
MNR222, CARD222, MNR389, CARD389 = "notice:MNR00222", "card:167501908", "notice:MNR00389", "card:167419846"
ACC, TRA = "Munich accession cards", "Munich transfer cards"
MNR54, CARD54, MNR130, MNR165, INV = "notice:MNR00054", "card:167420001", "notice:MNR00130", "notice:MNR00165", "museum:joconde:M0457000348"
NGA2 = "museum:nga:2"
GETTY = "museum:getty:951295b7-dfb2-42fa-b06e-5a1c350dd88d"
AIC14650, AIC68395, MISIA, WALTERS, AIC16257, NGA52167 = "museum:aic:14650", "museum:aic:68395", "museum:joconde:M5060000032", "museum:walters:1931", "museum:aic:16257", "museum:nga:52167"


def stop(record, step, layer, place, written, words, field, how, y0=None, y1=None, date_words=None, date_how=None, stated_from=None, stated_to=None, status="placed"):
    return (record, step, layer, status, place, written, words, field, how, None, "fr", y0, y1, date_words, date_how, stated_from, stated_to, None, 0)


def dated(record, step, place, written, words, year, field="Historique", layer="owner"):
    return stop(record, step, layer, place, written, words, field, "text", year, year, str(year), "stated", year, year)


def unplaced(record, step, words, year, field="Historique"):
    return stop(record, step, "owner", None, None, words, field, "field", year, year, str(year), "stated", year, year, status="none")


def ranged(record, step, place, written, words, first, last, date_words=None):
    return stop(record, step, "owner", place, written, words, "Ownership step: text", "text", first, last, date_words or f"{first} to {last}", "stated", first, last)


def acquired(record, step, place, name, year):
    return stop(record, step, "museum", place, name, f"Museum: {name}", "Museum", "field", year, 2026, f"Acquired {year}, held now", "now", year, year)


def listing(record, step, place, written, words, year, field="Ownership step: text"):
    return stop(record, step, "owner", place, written, words, field, "text", year, year, str(year), "stated", year, year)


SENT_PAYNE = "Oliver H. Payne; 1917 - 2014; sold, Christie's, New York, November 5, 2014, lot 16, to Otto Naumann for the J. Paul Getty Museum."
SENT_MURER = "possibly sold by Eugène Murer, Paris, to Durand-Ruel, Paris, 1896 [according to Daulte 1971]"
SENT_KNOEDLER = "sold to Colnaghi, London, Dec. 1906, with a half-share owned by Knoedler, Paris and New York [Colnaghi stock card]"
SENT_TEDESCO = "sold by 1922[2] to (Tedesco Frères, Paris) and (Paul Rosenberg and Co., New York, London and Paris)"
SENT_ROCHLITZ = "Le panneau est acquis chez Gustav Rochlitz, Paris, par Karl Haberstock, Berlin, le 1er décembre 1940, numéro d'inventaire 1940/141, reporté à 1941/106 (2)."
SENT_LOEB = "Sold through Pierre Loeb (1897–1964), Paris, to Patrick M. Sweeney, New York, 1924 [letter from James Sweeney, Sept. 1, 1975, in curatorial file]"
SENT_MATTHIESEN = "sold February 1931, as a painting by Rembrandt, through (Matthiesen Gallery, Berlin; P. & D. Colnaghi & Co., London; and M. Knoedler & Co., New York) to Andrew W. Mellon, Pittsburgh and Washington, D.C"
SENT_WISSELINGH = "(van Wisselingh, London); (William Macbeth, New York, 1908)"
SENT_1951 = "il est attribué au musée du Louvre (département des peintures) en 1951 (6), et déposé au musée de Grenoble la même année"
SENT_MNR5 = "Le tableau est transféré à Alt Aussee (numéro 6447) lors de la débâcle allemande, puis au Central Collecting Point de Munich le 22 octobre 1945 ;"
SENT_1918 = "purchased January 1918 by Andrew W. Mellon, Pittsburgh and Washington, D.C"
MORE_STOPS = [
    unplaced(BOUDIN, 0, "Le tableau est acheté à Eugène Boudin par M. Detrimont en mai 1883 ;", 1883),
    dated(BOUDIN, 1, "paris", "Paris", "il est présenté à la vente Raynaly, à l'hôtel Drouot, Paris, le 19 décembre 1923", 1923),
    dated(BOUDIN, 2, "drouot", "hôtel Drouot", "il est présenté à la vente Raynaly, à l'hôtel Drouot, Paris, le 19 décembre 1923", 1923),
    dated(BOUDIN, 3, "london", "Londres", "Puis il est présenté à la vente du Captain John Audley Harvey, à Londres, chez Christie's, le 30 mars 1928", 1928),
    dated(BOUDIN, 4, "paris", "Paris", "Le tableau est acheté 780 000 F à Cornelius Postma, Paris, par Maria Almas Dietrich le 12 novembre 1943", 1943),
    stop(BOUDIN, 5, "depot", "ccp-munich", "Central Collecting Point de Munich", "Le tableau est enregistré au Central Collecting Point de Munich sous le numéro 4833 ;", "Historique", "text", 1945, 1951, "No date", "place"),
    unplaced(BOUDIN, 6, "il est rapatrié vers la France par le quatorzième convoi en provenance de Munich le 30 octobre 1946", 1946),
    dated(BOUDIN, 7, "louvre", "musée du Louvre", SENT_1951, 1951),
    dated(BOUDIN, 8, "grenoble", "Grenoble", SENT_1951, 1951),
    dated(BOUDIN, 9, "orsay", "musée d'Orsay", "Le tableau est confié à la garde du musée d'Orsay en 1986 (8).", 1986),
    stop(BOUDIN, 10, "museum", "grenoble", "Grenoble", "musée de Grenoble ; Auvergne-Rhône-Alpes ; Isère ; Grenoble", "Localisation", "field", 2026, 2026, "Held now", "now"),
    stop(BCARD, 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field", 1943, 1945, "By 19.7.45, the arrival date in the machine reading", "by", None, 1945),
    stop(BCARD, 1, "depot", "ccp-munich", ACC, f"Series: {ACC}", "Series", "series", 1945, 1945, "Arrival 19.7.45", "machine", 1945, 1945),
    # A card whose trail ends at the collecting point: the records stop there after its arrival.
    stop("card:500", 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field", 1943, 1945, "By 2.7.45, the arrival date in the machine reading", "by", None, 1945),
    stop("card:500", 1, "depot", "ccp-munich", ACC, f"Series: {ACC}", "Series", "series", 1945, 1945, "Arrival 2.7.45", "machine", 1945, 1945),
    # Another card under 8562 with another sub-number and subject: another object, and the same linked picture.
    stop("card:501", 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field", 1943, 1945, "By 2.7.45, the arrival date in the machine reading", "by", None, 1945),
    # A museum's painting: a dealer in Paris in 1940, then the museum, which acquired it in 1951 and opened in 1986.
    dated("museum:orsay:1", 0, "paris", "Paris", "sold to a dealer, Paris, 1940", 1940, field="Ownership step: place"),
    stop("museum:orsay:1", 1, "museum", "orsay", "Musée d'Orsay", "Museum: Musée d'Orsay", "Museum", "field", 1951, 2026, "Acquired 1951, held now", "now", 1951, 1951),
    stop("museum:louvre:2", 0, "museum", "louvre", "Louvre", "Museum: Louvre", "Museum", "field", 1920, 2026, "Acquired 1920, held now", "now", 1920, 1920),
    # A museum's painting sold from Paris to New York: a place across an ocean, in the words and not drawn.
    dated("museum:met:3", 0, "paris", "Paris", "sold, Paris, 1930", 1930, field="Ownership step: place"),
    dated("museum:met:3", 1, "new-york", "New York", "sold to a collector, New York, 1931", 1931, field="Ownership step: place"),
    # MNR 5 (B2): its Localisation is the Louvre, after London; "now" is a stop of its own, not Paris 1943.
    dated(MNR5, 0, "paris", "Paris", "Le tableau est acheté à Paris par l'intermédiaire de Maria Almas Dietrich pour 15 000 RM", 1943),
    dated(MNR5, 1, "aussee", "Alt Aussee", SENT_MNR5, 1945, layer="depot"),
    dated(MNR5, 2, "ccp-munich", "Central Collecting Point de Munich", SENT_MNR5, 1945, layer="depot"),
    unplaced(MNR5, 3, "Le tableau est rapatrié vers la France par le trente-sixième convoi en provenance de Munich le 3 juin 1949 ;", 1949),
    dated(MNR5, 4, "louvre", "musée du Louvre", "Le tableau est attribué au musée du Louvre (département des Peintures) par l'Office des Biens et Intérêts Privés en 1950.", 1950),
    dated(MNR5, 5, "london", "Londres", "Puis il est déposé au Mobilier national (Ambassade de France à Londres) de 1950 (3) à 1999.", 1950),
    stop(MNR5, 6, "museum", "louvre", "Paris", "musée du Louvre ; département des Peintures ; Île-de-France ; Paris ; Paris", "Localisation", "field", 2026, 2026, "Held now", "now"),
    stop(MNR5CARD, 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field", 1943, 1945, "By 22.10.45, the arrival date in the machine reading", "by", None, 1945),
    stop(MNR5CARD, 1, "depot", "ccp-munich", ACC, f"Series: {ACC}", "Series", "series", 1945, 1949, "Arrival 22.10.45, exit 1949", "machine", 1945, 1949),
    # NGA 1937.1.98 (B2): Pittsburgh and Washington 1918, Pittsburgh 1934, the gift in 1937; "now" is the National Gallery, its own stop.
    stop(NGA105, 0, "owner", "london", "London", "(Asher Wertheimer, London)", "Ownership step: place", "field"),
    dated(NGA105, 1, "london", "London", "sold September 1916 to (M. Knoedler & Co., London)", 1916, field="Ownership step: text"),
    stop(NGA105, 2, "owner", "new-york", "New York", "(M. Knoedler & Co., New York)", "Ownership step: text", "text"),
    dated(NGA105, 3, "pittsburgh", "Pittsburgh", SENT_1918, 1918, field="Ownership step: text"),
    dated(NGA105, 4, "washington", "Washington", SENT_1918, 1918, field="Ownership step: text"),
    dated(NGA105, 5, "pittsburgh", "Pittsburgh", "deeded December 1934 to The A.W. Mellon Educational and Charitable Trust, Pittsburgh", 1934, field="Ownership step: text"),
    unplaced(NGA105, 6, "gift 1937 to NGA", 1937, field="Ownership step"),
    stop(NGA105, 7, "museum", "nga", "National Gallery of Art", "Museum: National Gallery of Art", "Museum", "field", 1937, 2026, "Acquired 1937, held now", "now", 1937, 1937),
    # MNR 222 (S1): the notice's undated collecting point joins the card's arrival, after the card's depot.
    dated(MNR222, 0, "berlin", "Berlin", "qui le revend 150 000 F à Lange Krüger, Berlin, en octobre 1941", 1941),
    stop(MNR222, 1, "depot", "ccp-munich", "Central Collecting Point de Munich", "Le tableau est transporté au Central Collecting Point de Munich ;", "Historique", "text", 1945, 1951, "No date", "place"),
    stop(CARD222, 0, "depot", "wiesentheid", "wiesentheid", "Depot: wiesentheid", "Depot", "field", 1939, 1946, "By 20.2.46, the arrival date in the machine reading", "by", None, 1946),
    stop(CARD222, 1, "depot", "ccp-munich", ACC, f"Series: {ACC}", "Series", "series", 1946, 1948, "Arrival 20.2.46, exit 3.12.48", "machine", 1946, 1948),
    stop(CARD222, 2, "exit", "paris", "Paris", "Exit 3.12.48 to Paris", "Exit", "machine", 1948, 1948, "3.12.48", "machine", 1948, 1948),
    # MNR 389 (S1): the card's undated depot is not the work's first stop.
    unplaced(MNR389, 0, "Il entre en juillet 1943 dans la collection Goering ;", 1943),
    stop(MNR389, 1, "depot", "carinhall", "Carinhall", "il est conservé à Carinhall (4).", "Historique", "text"),
    stop(MNR389, 2, "owner", "berchtesgaden", "Berchtesgaden", "Lors de la débâcle allemande, le tableau est mis à l'abri à Berchtesgaden, sous le numéro 1721.", "Historique", "text"),
    dated(MNR389, 3, "ccp-munich", "Central Collecting Point de Munich", "Il est transporté au Central Collecting Point de Munich le 5 août 1945 ;", 1945, layer="depot"),
    stop(CARD389, 0, "depot", "berchtesgaden", "Berchtesgaden", "Depot: Berchtesgaden", "Depot", "field"),
    stop(CARD389, 1, "depot", "ccp-munich", ACC, f"Series: {ACC}", "Series", "series", 1945, 1951, "No date on this card. The collecting point worked 1945 to 1951", "place"),
    stop(CARD389, 2, "exit", "paris", "Paris", "Exit 9.9.46 to Paris", "Exit", "machine", 1946, 1946, "9.9.46", "machine", 1946, 1946),
    # Minor 1: a notice step dated only by its depot's years, "lors de la débâcle allemande".
    dated("notice:MNR00006", 0, "paris", "Paris", "Le tableau est acheté à Paris en 1942", 1942),
    stop("notice:MNR00006", 1, "depot", "aussee", "Alt Aussee", "Le tableau est mis à l'abri à Alt Aussee lors de la débâcle allemande.", "Historique", "text", 1943, 1945,
         "No date in this sentence. The place worked 1943 to 1945", "place"),
    # S4: one object on two cards of different series, the same numbers, subjects alike, one artist blank; a third with another sub-number.
    stop("card:700", 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field", 1943, 1945, "By 3.7.45, the arrival date in the machine reading", "by", None, 1945),
    stop("card:701", 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field", 1943, 1945, "By 3.7.45, the arrival date in the machine reading", "by", None, 1945),
    stop("card:702", 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field", 1943, 1945, "By 3.7.45, the arrival date in the machine reading", "by", None, 1945),
    # A set: one series writes the same numbers on two cards, so no card under them is joined to another series' card.
    *[stop(f"card:71{i}", 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field") for i in range(3)],
    # S3: a city one card names as its depot.
    stop("card:777", 0, "depot", "paris", "Paris", "Depot: Paris", "Depot", "field"),
    # R2, MNR 54: Berlin 1941, a sentence that looks back to 1940, then Berchtesgaden at the collapse (the card: by 27.7.45).
    dated(MNR54, 0, "berlin", "Berlin", "Le tableau est acheté par Hermann Goering à Berlin en 1941.", 1941),
    unplaced(MNR54, 1, "La chronologie est un peu différente dans le catalogue Goering, où il est inscrit dès le 22 décembre 1940.", 1940),
    stop(MNR54, 2, "owner", "berchtesgaden", "Berchtesgaden", "Lors de la débâcle allemande, le tableau est mis à l'abri à Berchtesgaden.", "Historique", "text"),
    stop(CARD54, 0, "depot", "berchtesgaden", "Berchtesgaden", "Depot: Berchtesgaden", "Depot", "field", 1939, 1945, "By 27.7.45, the arrival date in the machine reading", "by", None, 1945),
    stop(CARD54, 1, "depot", "ccp-munich", ACC, f"Series: {ACC}", "Series", "series", 1945, 1945, "Arrival 27.7.45", "machine", 1945, 1945),
    # R3, MNR 130: Paris 1920, then dated steps that name no place, then the Louvre's paperwork, then held now at the Louvre.
    dated(MNR130, 0, "paris", "Paris", "Le tableau est présenté à la vente, Paris, galerie Georges Petit, le 8 mars 1920 ;", 1920),
    unplaced(MNR130, 1, "il est vendu en 1941 au Kaiser-Wilhelm Museum de Krefeld ;", 1941),
    unplaced(MNR130, 2, "Il est rapatrié vers la France en 1948.", 1948),
    dated(MNR130, 3, "louvre", "musée du Louvre", "Il est attribué au musée du Louvre en 1950.", 1950),
    unplaced(MNR130, 4, "Il est déposé au Mobilier national de 1969 à 1971.", 1969),
    stop(MNR130, 5, "owner", "louvre", "musée du Louvre", "Le tableau est actuellement conservé au département des peintures de musée du Louvre.", "Historique", "text"),
    stop(MNR130, 6, "museum", "louvre", "Paris", "musée du Louvre ; département des Peintures ; Île-de-France ; Paris ; Paris", "Localisation", "field", 2026, 2026, "Held now", "now"),
    # Minor 2, MNR 165: attributed to the Louvre, held now at Orsay, 0.7 km off: two museums are never one place.
    dated(MNR165, 0, "louvre", "musée du Louvre", "Il est attribué au musée du Louvre en 1950.", 1950),
    stop(MNR165, 1, "museum", "orsay", "Paris", "musée d'Orsay ; Paris", "Localisation", "field", 2026, 2026, "Held now", "now"),
    # Minor 1, Joconde M0457000348: the export read "INV 1593" as a year at the Louvre, which opened in 1793.
    stop(INV, 0, "owner", "louvre", "Musée du Louvre", "Musée du Louvre, département des peintures INV 1593", "Ownership step: text", "text", 1593, 1593, "1593", "stated", 1593, 1593),
    stop(INV, 1, "museum", "nimes", "musée des beaux-arts, Nîmes", "Museum: musée des beaux-arts, Nîmes", "Museum", "field", 2014, 2026, "Acquired 2014, held now", "now", 2014, 2014),
    # A gift to the museum that holds the work now, four years before it opened, as the Walters' 1931 bequest (opened 1934).
    dated(NGA2, 0, "washington", "Washington", "Andrew W. Mellon, Washington, 1930", 1930, field="Ownership step: place"),
    dated(NGA2, 1, "nga", "National Gallery of Art", "gift 1937 to the National Gallery of Art", 1937, field="Ownership step: text"),
    stop(NGA2, 2, "museum", "nga", "National Gallery of Art", "Museum: National Gallery of Art", "Museum", "field", 2026, 2026, "Held now", "now"),
    # Minor 5: New York, then the Cleveland Museum of Art (6 km from Cleveland's point) or Cleveland.
    dated("museum:cleveland:1", 0, "new-york", "New York", "sold, New York, 1920", 1920, field="Ownership step: place"),
    stop("museum:cleveland:1", 1, "museum", "cleveland-museum", "Cleveland Museum of Art", "Museum: Cleveland Museum of Art", "Museum", "field", 1925, 2026, "Acquired 1925, held now", "now", 1925, 1925),
    dated("museum:cleveland:2", 0, "new-york", "New York", "sold, New York, 1920", 1920, field="Ownership step: place"),
    dated("museum:cleveland:2", 1, "cleveland", "Cleveland", "sold to a collector, Cleveland, 1922", 1922, field="Ownership step: place"),
    # Review round 3, S1: a range's first year at the museum that holds the work now, before that museum acquired it.
    ranged(GETTY, 5, "new-york", "New York", "Oliver H. Payne; 1909 - 1917; by inheritance within his family.", 1909, 1917),
    ranged(GETTY, 6, "new-york", "New York", SENT_PAYNE, 1917, 2014),
    ranged(GETTY, 7, "getty", "Getty Museum", SENT_PAYNE, 1917, 2014),
    acquired(GETTY, 8, "getty", "J. Paul Getty Museum", 2014),
    ranged(AIC14650, 1, "paris", "Paris", SENT_MURER, 1896, 2010),
    ranged(AIC14650, 2, "aic", "Art Institute of Chicago", SENT_MURER, 1896, 2010),
    stop(AIC14650, 3, "owner", "chicago", "Chicago", "Mrs. Coburn, Chicago, by 1929", "Ownership step: text", "text", 1929, 1929, "by 1929", "stated", None, 1929),
    listing(AIC14650, 4, "aic", "Art Institute of Chicago", "bequeathed to the Art Institute of Chicago, 1933", 1933),
    acquired(AIC14650, 5, "aic", "Art Institute of Chicago", 1940),
    ranged(AIC68395, 1, "aic", "Art Institute of Chicago", "bequeathed by his wife, Kate Brewster (1897–1947) to the Art Institute of Chicago, Jan. 12, 1950", 1897, 1950),
    listing(AIC68395, 2, "chicago", "Chicago", "sold to Walter S. Brewster, Chicago, 1930", 1930),
    acquired(AIC68395, 3, "aic", "Art Institute of Chicago", 1950),
    ranged(MISIA, 0, "orsay", "musée d'Orsay", "1- à partir de 1910, dans la collection Misia Sert, Paris", 1910, 2007),
    acquired(MISIA, 1, "orsay", "musée d'Orsay, Paris", 2007),
    listing(WALTERS, 0, "walters", "Walters Art Museum", "by bequest, Walters Art Museum, 1931", 1931),
    acquired(WALTERS, 1, "walters", "Walters Art Museum", 1931),
    # A held-now row placed at a town: a sale in that town years before is not the holding, and keeps its year.
    listing("museum:joconde:town1", 0, "bordeaux", "Bordeaux", "vente Nairac, Bordeaux, 1957", 1957),
    stop("museum:joconde:town1", 1, "museum", "bordeaux", "Bordeaux", "Museum: Bordeaux", "Museum", "field", 1967, 2026, "Acquired 1967, held now", "now", 1967, 1967),
    # S2: one sentence's list of places is one stop.
    listing(AIC16257, 3, "london", "London", SENT_KNOEDLER, 1906),
    listing(AIC16257, 4, "paris", "Paris", SENT_KNOEDLER, 1906),
    listing(AIC16257, 5, "new-york", "New York", SENT_KNOEDLER, 1906),
    listing(AIC16257, 6, "new-york", "New York", "sold by Knoedler, New York, to Ryerson, Oct. 31, 1912", 1912),
    *[stop(NGA52167, 3 + i, "owner", p, w, SENT_TEDESCO, "Ownership step: text", "text", 1922, 1922, "by 1922", "stated", None, 1922)
      for i, (p, w) in enumerate((("paris", "Paris"), ("new-york", "New York"), ("london", "London"), ("paris", "Paris")))],
    listing(NGA52167, 7, "new-york", "New York", "acquired c. 1965 by (E.V. Thaw & Co, New York)", 1965),
    listing("museum:cleveland:deering", 0, "chicago", "Chicago", "Charles Deering, Chicago and Miami, 1910", 1910),
    listing("museum:cleveland:deering", 1, "miami", "Miami", "Charles Deering, Chicago and Miami, 1910", 1910),
    listing("museum:nga:josefowitz", 0, "geneva", "Geneva", "Samuel Josefowitz, Geneva and New York, 1975", 1975),
    listing("museum:nga:josefowitz", 1, "new-york", "New York", "Samuel Josefowitz, Geneva and New York, 1975", 1975),
    # A sentence that does state a sequence stays two stops.
    listing("museum:rijks:then", 0, "paris", "Paris", "sold to a dealer in Paris, then to a collector in London, 1920", 1920),
    listing("museum:rijks:then", 1, "london", "London", "sold to a dealer in Paris, then to a collector in London, 1920", 1920),
    listing("notice:puis", 0, "paris", "Paris", "Le tableau est vendu à Paris, puis à Londres, en 1920", 1920, field="Historique"),
    listing("notice:puis", 1, "london", "Londres", "Le tableau est vendu à Paris, puis à Londres, en 1920", 1920, field="Historique"),
    # Two dates of its own in one sentence are a sequence too.
    listing("museum:rijks:dates", 0, "paris", "Paris", "sold in Paris in 1920 and in London in 1925", 1920),
    listing("museum:rijks:dates", 1, "london", "London", "sold in Paris in 1920 and in London in 1925", 1925),
    # A list of places starts its own stop, with its own date, even after a stop at its first place.
    listing("museum:aic:headed", 0, "new-york", "New York", "consigned to de Hauke and Company, New York, 1929", 1929),
    listing("museum:aic:headed", 1, "new-york", "New York", "De Hauke and Company, New York and Chicago, 1930", 1930),
    listing("museum:aic:headed", 2, "chicago", "Chicago", "De Hauke and Company, New York and Chicago, 1930", 1930),
    # The first place of a list is a museum before it opened, held elsewhere now: the next place of the sentence counts.
    listing("museum:joconde:vieux", 0, "louvre", "Louvre", "Chapelle du Vieux Louvre, 1741, Paris", 1741),
    listing("museum:joconde:vieux", 1, "paris", "Paris", "Chapelle du Vieux Louvre, 1741, Paris", 1741),
    # A sale states seller then buyer: the export's own sentences.
    listing("notice:MNR00349x", 2, "paris", "Paris", SENT_ROCHLITZ, 1940, field="Historique"),
    listing("notice:MNR00349x", 3, "berlin", "Berlin", SENT_ROCHLITZ, 1940, field="Historique"),
    listing("museum:aic:23700", 0, "paris", "Paris", SENT_LOEB, 1924),
    listing("museum:aic:23700", 1, "new-york", "New York", SENT_LOEB, 1924),
    # NGA 81: one sale's joint dealers inside one bracket are one stop, then the buyer. Cleveland 121262: owners outside brackets.
    *[listing("museum:nga:81", 6 + i, p, w, SENT_MATTHIESEN, 1931) for i, (p, w) in enumerate((("berlin", "Berlin"), ("london", "London"), ("new-york", "New York"), ("pittsburgh", "Pittsburgh"), ("washington", "Washington")))],
    stop("museum:cleveland:121262", 0, "owner", "london", "London", SENT_WISSELINGH, "Ownership step: text", "text"),
    listing("museum:cleveland:121262", 1, "new-york", "New York", SENT_WISSELINGH, 1908),
    listing("museum:rijks:close", 0, "paris", "Paris", "sold in Paris in 1920 and in London in 1921", 1920),
    listing("museum:rijks:close", 1, "london", "London", "sold in Paris in 1920 and in London in 1921", 1921),
    # Minor 1: the export gives a last year and no first.
    stop("museum:nga:by", 0, "owner", "paris", "Paris", "sold by 1922 to a dealer, Paris", "Ownership step: text", "text", 1922, 1922, "by 1922", "stated", None, 1922),
]
STOP_COLUMNS = "record_id,step,layer,status,place_id,written,words,field,how,reason,lang,y0,y1,date_words,date_how,stated_from,stated_to,country,together"


def record(db, rid, kind, title, artist=None, thumb=None, source=None, fields=()):
    body = {"id": rid, "kind": kind, "kind_label": kind, "title": title, "artist": artist, "source": source or {"name": kind, "ref": rid.split(":", 1)[1]}, "fields": list(fields),
            "numbers": [], "compare": {}, "images": [], "reading": [], "chain": None, "checks": [], "size": [], "image_note": None, "unit": title}
    db.execute("insert into records values(?,?,?,?,?,?,?)", (rid, kind, title, artist, json.dumps(body["source"]), json.dumps(thumb) if thumb else None, json.dumps(body)))


def card(db, rid, title, artist, series=ACC):
    record(db, rid, "card", title, artist, source={"name": "National Archives", "ref": f"Card {rid.split(':')[1]}", "series": series})


def image(name, caption="c"):
    return {"file": f"{name:0>24}.jpg", "rights": "Public domain", "source": "Wikimedia Commons", "caption": caption}


def build(tmp_path):
    (tmp_path / "translations-en.json").write_text("{}", encoding="utf-8")
    make(tmp_path)
    db = sqlite3.connect(tmp_path / "records.sqlite")
    notice_fields = [{"label": "Technique", "value": "Toile ; peinture à l'huile", "lang": "fr"},
                     {"label": "Localisation", "value": "musée de Grenoble ; Auvergne-Rhône-Alpes ; Isère ; Grenoble", "lang": "fr"},
                     {"label": "Établissement affectataire", "value": "Paris ; musée d'Orsay", "lang": "fr"},
                     {"label": "Catégorie de MNR", "value": "Oeuvre dont l'historique est incomplet entre 1933 et 1945, en l'état des recherches actuelles.", "lang": "fr"}]
    record(db, BOUDIN, "notice", "L'Escaut à Anvers", "BOUDIN Eugène", source={"name": "French MNR notice", "ref": "MNR 188"}, fields=notice_fields)
    card(db, BCARD, "Harbour of Antwerp", "Boudin, [Blank]")
    record(db, "wikidata:Q17493818", "wikidata", "harbour of Antwerpen", "Eugène Boudin", thumb=image("1", "harbour of Antwerpen"), source={"name": "Wikidata", "ref": "Q17493818"})
    card(db, "card:500", "Cows", "Friedlaender, F")
    card(db, "card:501", "Another subject", "Friedlaender, F", series=TRA)
    record(db, "wikidata:Q8562", "wikidata", "Familienszene", "Friedrich Friedländer", thumb=image("2"), source={"name": "Wikidata", "ref": "Q8562"})
    # Munich number 2399: two Wikidata items state it, so the card under it gets no picture.
    card(db, "card:600", "Landscape", "Rubens, P P")
    record(db, "wikidata:Q2399a", "wikidata", "Bildnis", "Peter Paul Rubens", thumb=image("3"), source={"name": "Wikidata", "ref": "Q2399a"})
    record(db, "wikidata:Q2399b", "wikidata", "Allegorie", "Peter Paul Rubens", thumb=image("4"), source={"name": "Wikidata", "ref": "Q2399b"})
    # One item states the number, but its artist is another.
    card(db, "card:799", "Still life", "Kalf, W")
    record(db, "wikidata:Q777", "wikidata", "Bildnis eines Mannes", "Rembrandt", thumb=image("5"), source={"name": "Wikidata", "ref": "Q777"})
    record(db, "wikidata:Q66317305", "wikidata", "Portrait d'amiral", "Franz Xaver Winterhalter", thumb=image("6", "Portrait d'amiral"), source={"name": "Wikidata", "ref": "Q66317305"})
    record(db, "wikidata:Q111637221", "wikidata", "Südliche Landschaft", "Unknown", thumb=image("7", "Südliche Landschaft"), source={"name": "Wikidata", "ref": "Q111637221"})
    record(db, "museum:orsay:1", "museum", "A view", "Someone", source={"name": "Musée d'Orsay", "ref": "RF 1"})
    record(db, "museum:louvre:2", "museum", "A portrait", "Someone")
    record(db, "museum:met:3", "museum", "A sale", "Someone")
    record(db, MNR5, "notice", "Paysage avec oratoire", "Anonyme", source={"name": "French MNR notice", "ref": "MNR 5"})
    card(db, MNR5CARD, "Landscape with shrine and figure", None)
    record(db, NGA105, "museum", "George IV as Prince of Wales", "Gainsborough Dupont", source={"name": "National Gallery of Art", "ref": "1937.1.98"})
    record(db, MNR222, "notice", "L'église Saint-Jacques à Dieppe", "PISSARRO Camille", source={"name": "French MNR notice", "ref": "MNR 222"})
    card(db, CARD222, "French Cathedral and Street", "Pissarro, C")
    record(db, MNR389, "notice", "L'Arrestation du Christ", "MAÎTRE DE L'AUTEL DE BEYGHEM", source={"name": "French MNR notice", "ref": "MNR 389"})
    card(db, CARD389, "Christ Led To Golgatha", "Perdoux, [Blank]")
    record(db, "notice:MNR00006", "notice", "Paysage avec tombeau", "Anonyme", source={"name": "French MNR notice", "ref": "MNR 6"})
    card(db, "card:700", "View of Stettin", "Most, Ludwig")
    card(db, "card:701", "View of Tettin", None, series=TRA)
    card(db, "card:702", "Seaweed", "Stockmann, Walter", series=TRA)
    card(db, "card:710", "Chair", None)
    card(db, "card:711", "Chair", None)
    card(db, "card:712", "Chair", None, series=TRA)
    card(db, "card:777", "Chair", None)
    record(db, MNR54, "notice", "Paysage", "Anonyme", source={"name": "French MNR notice", "ref": "MNR 54"})
    card(db, CARD54, "Landscape", None)
    record(db, MNR130, "notice", "Démolition de l'abbaye de Montmartre", "MOREAU Louis-Gabriel", source={"name": "French MNR notice", "ref": "MNR 130"})
    record(db, MNR165, "notice", "Portrait", "Anonyme", source={"name": "French MNR notice", "ref": "MNR 165"})
    record(db, INV, "museum", "Vue intérieure de la cathédrale Notre-Dame à Anvers", "Neefs Pieter", source={"name": "Joconde", "ref": "M0457000348"})
    record(db, "museum:cleveland:1", "museum", "A view", "Someone")
    record(db, "museum:cleveland:2", "museum", "A sale", "Someone")
    record(db, NGA2, "museum", "A gift", "Someone", source={"name": "National Gallery of Art", "ref": "1937.1.2"})
    numbers = [("mnr", "188", "MNR 188", "stated", BOUDIN), ("mnr", "188", "MNR 188", "stated", "wikidata:Q17493818"), ("munich", "4833", "4833 Aussee 3482", "stated", BCARD),
               ("munich", "8562", "8562 Aussee 3809", "stated", "card:500"), ("munich", "8562", "8562 Aussee 3809/2", "stated", "card:501"), ("munich", "8562", "8562", "stated", "wikidata:Q8562"),
               ("munich", "2399", "2399", "stated", "card:600"), ("munich", "2399", "2399", "stated", "wikidata:Q2399a"), ("munich", "2399", "2399", "stated", "wikidata:Q2399b"),
               ("munich", "77", "77", "stated", "card:799"), ("munich", "77", "77", "stated", "wikidata:Q777"),
               ("mnr", "234", "MNR 234", "stated", NOTICE), ("mnr", "234", "MNR 234", "stated", "wikidata:Q66317305"), ("munich", "1758", "1758", "stated", "wikidata:Q111637221"),
               ("munich", "17468", "17468 / Coburg 60", "stated", "card:700"), ("munich", "17468", "17468/Coburg 60", "stated", "card:701"),
               ("munich", "17468", "17468/Coburg 60/2", "stated", "card:702"),
               ("munich", "30000", "30000 Aussee 1", "stated", "card:710"), ("munich", "30000", "30000 Aussee 1", "stated", "card:711"), ("munich", "30000", "30000/Aussee 1", "stated", "card:712")]
    db.executemany("insert into numbers values(?,?,?,?,?,null)", numbers)
    db.executemany("insert into finding_records values(?,?,?)", [("number-MNR00234", NOTICE, 0), ("number-MNR00234", "wikidata:Q111637221", 1), ("number-MNR00234", "wikidata:Q66317305", 2),
                                                                ("artist-Q8562", "wikidata:Q8562", 0), ("artist-Q8562", "card:500", 1)])
    db.commit()
    db.close()
    db = sqlite3.connect(tmp_path / "places.sqlite")
    db.executemany("insert into places values(?,?,?,?,?,?,?,?)", MORE_PLACES)
    db.executemany(f"insert into stops({STOP_COLUMNS}) values({','.join('?' * 19)})", MORE_STOPS)
    db.executemany("insert into joins values(?,?,?,?)", [(BOUDIN, BCARD, "link", "Wikidata item Q17493818 states MNR 188 and Munich number 4833, and the artist's family name agrees."),
                                                        (MNR5, MNR5CARD, "link", "Wikidata item Q111647990 states MNR 5 and Munich number 11233."),
                                                        (MNR222, CARD222, "link", "Wikidata item Q17493499 states MNR 222 and Munich number 20091."),
                                                        (MNR389, CARD389, "link", "Wikidata item Q111651361 states MNR 389 and Munich number 6771."),
                                                        (MNR54, CARD54, "link", "Wikidata item Q1 states MNR 54 and Munich number 1.")])
    db.commit()
    db.close()


@pytest.fixture()
def index(tmp_path):
    build(tmp_path)
    records = W.RecordStore(tmp_path / "records.sqlite")
    return WK.WorkIndex(PM.PlaceStore(tmp_path / "places.sqlite", records), records, opened=OPENED)


def at(index, rid, year):
    work = index.work_of(rid)
    found = WK.position(work.trail, year, index.data()["opened"], WK.closing_run(work.trail, index.data()["collecting"]))
    return (found[0].place, found[1]) if found else None


def numbered(page):
    return [(s["n"], s["place"]["id"]) for s in page["stops"] if s["n"] is not None]


def test_a_work_is_its_joined_records_its_confirmed_links_and_a_shared_mnr_number(index):
    assert index.work_of(NOTICE) is index.work_of(CARD)
    boudin = index.work_of(BOUDIN)
    assert set(boudin.records) == {BOUDIN, BCARD, "wikidata:Q17493818"}
    assert index.work_of("wikidata:Q17493818") is boudin
    assert set(index.work_of(NOTICE).records) == {NOTICE, CARD, "wikidata:Q66317305"}
    # A shared Munich number alone joins nothing: 8562's two cards write different sub-numbers and subjects.
    assert index.work_of("card:500").records == ("card:500",)
    assert index.work_of("wikidata:Q2399a") is None     # no placed stop: not on the map


def test_two_cards_of_different_series_that_are_one_object_are_one_work_and_the_page_says_why(index):
    assert index.work_of("card:700") is index.work_of("card:701")          # "View of Stettin" / "View of Tettin", one artist blank
    assert index.work_of("card:702") is not index.work_of("card:700")      # 17468/Coburg 60/2: another sub-number
    assert len({id(index.work_of(f"card:71{i}")) for i in range(3)}) == 3  # one series writes 30000 Aussee 1 twice: a set, no join
    why = next(j for j in index.work("card:700")["joins"] if j["kind"] == "series")
    assert "write the same numbers" in why["why"] and "17468 / Coburg 60" in why["why"]
    assert WK.number_parts("17547 / Couburg 139/13") == WK.number_parts("17547/Coburg 139/13") != WK.number_parts("17547/Coburg 139/1")
    same = {"series": ACC, "parts": ("1",), "title": "Portrait of A Young Man", "artist": None}
    assert WK.same_card_object(same, {**same, "series": TRA, "title": "Portr, of A Young Man"})
    assert not WK.same_card_object(same, {**same, "title": "Portr, of A Young Man"})              # one series: the export's own twin rule
    assert not WK.same_card_object(same, {**same, "series": TRA, "title": "Port of Stettin"})
    assert not WK.same_card_object({**same, "artist": "Hals, F"}, {**same, "series": TRA, "artist": "Rembrandt"})
    # Every reason a work's records are read together is named on its page.
    kinds = {j["kind"] for j in index.work(BOUDIN)["joins"]}
    assert kinds == {"link", "mnr"}


def test_where_a_work_is_each_year_and_how_the_place_is_known(index):
    assert at(index, NOTICE, 1941) == ("paris", "dated")
    assert at(index, NOTICE, 1944) == ("munich", "dated")
    # 1945: the card's arrival, which the machine reading dates, outranks the depot rule and the notice's undated point.
    assert at(index, NOTICE, 1945) == ("ccp-munich", "dated")
    assert at(index, NOTICE, 1949) == ("ccp-munich", "dated")
    # 1950: the card's exit to France names no place to draw, and the Louvre step is paperwork while the work is held at Brest.
    assert at(index, NOTICE, 1950) is None
    assert at(index, NOTICE, 1960) == ("brest", "dated")
    assert at(index, NOTICE, 2026) == ("brest", "museum")
    assert at(index, "card:500", 1944) == ("aussee", "rule")
    assert at(index, "card:500", 1939) is None
    # In 1943 the notice dates a stop in Paris; the card's depot is only the rule's, so the dated stop holds.
    assert at(index, BOUDIN, 1943) == ("paris", "dated")
    assert at(index, BOUDIN, 1944) == ("aussee", "rule")


def test_a_paperwork_step_places_a_work_only_where_it_is_held_now(index):
    # B3, the Boudin: deposited at Grenoble in 1951, "confié à la garde du musée d'Orsay" in 1986, held now at Grenoble.
    assert at(index, BOUDIN, 1951) == ("grenoble", "dated")
    assert at(index, BOUDIN, 1990) == ("grenoble", "dated")
    assert at(index, BOUDIN, 2025) == ("grenoble", "dated")
    assert index.year(1990)["places"] and all(p["id"] != "orsay" for p in index.year(1990)["places"] if p["dated"])
    # MNR 5 is attributed to the Louvre in 1950 and held there now, so the Louvre keeps its years.
    louvre = next(s for s in index.work_of(MNR5).trail if s.place == "louvre" and s.paper)
    assert louvre.holds is True
    assert at(index, MNR5, 1960) == ("london", "dated")       # the deposit in London, after the Louvre's paperwork
    assert at(index, MNR5, 2026) == ("louvre", "museum")


def test_the_records_going_on_from_a_collecting_point_with_no_place_leave_the_work_unplaced(index):
    # Minor 2: the Boudin's notice "rapatrié vers la France … 1946" after its undated collecting point.
    assert at(index, BOUDIN, 1946) == ("ccp-munich", "rule")
    assert at(index, BOUDIN, 1947) is None
    assert at(index, BOUDIN, 1950) is None


def test_a_notice_step_at_the_german_collapse_starts_at_its_depot_last_year(index):
    # Minor 1: "mis à l'abri à Alt Aussee lors de la débâcle allemande", dated only by the depot's 1943 to 1945.
    assert at(index, "notice:MNR00006", 1943) == ("paris", "dated")
    assert at(index, "notice:MNR00006", 1944) == ("paris", "dated")
    assert at(index, "notice:MNR00006", 1945) == ("aussee", "rule")


def test_no_work_sits_at_a_museum_before_it_opened(index):
    assert at(index, "museum:orsay:1", 1960) == ("paris", "dated")
    assert at(index, "museum:orsay:1", 1986) == ("orsay", "museum")
    assert at(index, "museum:louvre:2", 1925) == ("louvre", "museum")
    assert at(index, NGA105, 1938) == ("pittsburgh", "dated")       # the gift of 1937, to a museum that opened in 1941
    assert at(index, NGA105, 1941) == ("nga", "museum")
    assert "versailles" not in index.data()["opened"]                  # a palace's building date is no museum's


def test_a_trail_that_ends_at_a_collecting_point_stops_there_after_its_last_date(index):
    assert at(index, "card:500", 1945) == ("ccp-munich", "dated")
    assert at(index, "card:500", 1946) == ("ccp-munich", "stopped")


def test_the_year_answer_splits_each_place_and_counts_every_work(index):
    d = index.year(1944)
    assert d["works"] == len(index.data()["works"])
    by = {p["id"]: p for p in d["places"]}
    assert by["aussee"]["dated"] == 0 and by["aussee"]["rule"] >= 2
    assert sum(d["placed"].values()) == sum(p["dated"] + p["museum"] + p["rule"] for p in d["places"])
    assert d["first_years"] == [{"id": "aussee", "name": "Alt Aussee", "year": 1943}]       # minor 9: read from the export
    with pytest.raises(ValueError):
        index.year(1899)


def test_a_picture_is_the_work_own_image_or_one_wikidata_item_naming_the_number_and_the_artist(index):
    assert index.picture(index.work_of(BOUDIN))["record"] == "wikidata:Q17493818"
    assert index.picture(index.work_of(BOUDIN))["caption"].startswith("Picture from Wikidata item Q17493818")
    via = index.picture(index.work_of("card:500"))
    assert via["record"] == "wikidata:Q8562" and via["via"]["number"] == "8562 Aussee 3809"     # Friedlaender and Friedländer agree
    assert "not proof they are one object" in via["caption"]


def test_a_number_two_items_state_or_an_artist_that_differs_gives_no_picture(tmp_path):
    build(tmp_path)
    db = sqlite3.connect(tmp_path / "places.sqlite")
    db.executemany(f"insert into stops({STOP_COLUMNS}) values({','.join('?' * 19)})",
                   [stop("card:600", 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field"), stop("card:799", 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field")])
    db.commit()
    db.close()
    records = W.RecordStore(tmp_path / "records.sqlite")
    index = WK.WorkIndex(PM.PlaceStore(tmp_path / "places.sqlite", records), records, opened=OPENED)
    assert index.work_of("card:600").records == ("card:600",) and index.work_of("card:600").picture is None
    assert index.work_of("card:799").picture is None


def test_paperwork_is_read_from_the_verb_before_the_place():
    assert WK.paperwork("musée du Louvre", SENT_1951) == "attribué"
    assert WK.paperwork("Grenoble", SENT_1951) is None
    assert WK.paperwork("musée d'Orsay", "Le tableau est confié à la garde du musée d'Orsay en 1986 (8).").startswith("confié à la garde")
    assert WK.paperwork("Paris", "un lot d’œuvres confiées par un officier allemand en poste à Paris") is None
    assert WK.paperwork("Alt Aussee", "Le tableau est transféré à Alt Aussee") is None
    # Minor 15: a museum given the work to keep.
    assert WK.paperwork("musée du Louvre", "puis confié au musée du Louvre (département des Peintures) par l'Office des Biens et Intérêts Privés") == "confié"
    assert WK.paperwork("musée du Louvre", "L’œuvre est remise par l’Office des biens et intérêts privés au musée du Louvre en 1967") == "remise"


def test_a_work_page_numbers_its_stops_and_joins_them_only_where_the_records_leave_nothing_between(index):
    d = index.work(BCARD)
    assert d["id"] == BOUDIN and d["picture"]["record"] == "wikidata:Q17493818"
    assert [f["label"] for f in d["fields"]] == ["Localisation", "Établissement affectataire", "Catégorie de MNR"]
    assert d["munich"] == ["4833"] and d["mnr"] == ["MNR 188"] and d["material"] == "Toile ; peinture à l'huile"
    assert numbered(d) == [(1, "drouot"), (2, "london"), (3, "paris"), (4, "aussee"), (5, "ccp-munich"), (6, "louvre"), (7, "grenoble"), (8, "orsay"), (9, "grenoble")]
    stops = [s for s in d["stops"] if s["n"] is not None]
    assert d["stops"][0]["n"] is None and d["stops"][0]["year"] == 1883 and d["stops"][0]["year_words"] == "1883"
    aussee = stops[3]
    assert aussee["year_words"] == "by 19.7.45" and aussee["year"] is None and aussee["span"] == [None, 1945]
    assert stops[4]["year_words"] == "19.7.45" and stops[4]["sources"] == ["Munich card 4833", "French notice"]
    # B2: "now" is on the last stop only, Grenoble, a stop of its own after the Orsay paperwork.
    assert [s["n"] for s in stops if s["now"]] == [9]
    # "to today" from Grenoble 1951: only the Orsay paperwork lies between, and nothing the records date.
    assert (stops[8]["since"], stops[8]["since_n"]) == (1951, 7)
    assert stops[5]["paper"] == "attribué" and stops[7]["paper"].startswith("confié à la garde")
    assert stops[5]["shared_date"] and stops[6]["shared_date"] and not stops[2]["shared_date"]      # minor 13: one 1951 for the Louvre and Grenoble
    lines = {(x["from"], x["to"]): x for x in d["lines"]}
    # S5: no line into or out of paperwork (6, 8): the stop before is joined to the stop after, and Grenoble to Grenoble is no line.
    assert set(lines) == {(1, 2), (2, 3), (3, 4), (4, 5), (5, 7)}
    assert lines[(4, 5)]["solid"] and lines[(4, 5)]["why"] == "card"
    assert not lines[(3, 4)]["solid"] and not lines[(5, 7)]["solid"]


def test_now_is_never_put_on_a_stop_that_later_stops_follow(index):
    # B2, MNR 5: Paris 1943 is not "now"; the Louvre, after London, is a stop of its own.
    mnr5 = index.work(MNR5)
    assert numbered(mnr5) == [(1, "paris"), (2, "aussee"), (3, "ccp-munich"), (4, "louvre"), (5, "london"), (6, "louvre")]
    assert [s["n"] for s in mnr5["stops"] if s["now"]] == [6]
    # B2, NGA 1937.1.98: not "Washington · now · 1918 to today"; the National Gallery is its own stop, after Pittsburgh 1934.
    nga = index.work(NGA105)
    assert numbered(nga) == [(1, "london"), (2, "new-york"), (3, "pittsburgh"), (4, "pittsburgh"), (5, "nga")]
    now = [s for s in nga["stops"] if s["now"]]
    assert [s["n"] for s in now] == [5] and now[0]["year"] == 1937
    # R1: the year column says "Acquired 1937"; the badge says "now". A held-now row with no year of its own reads "today".
    assert now[0]["year_words"] == "Acquired 1937" and now[0]["since"] == 1937
    assert [s["year_words"] for s in mnr5["stops"] if s["now"]] == ["today"]
    for page in (mnr5, nga, index.work(BOUDIN)):
        stops = [s for s in page["stops"] if s["n"] is not None]
        for i, s in enumerate(stops):
            assert not s["now"] or all(t["place"]["id"] == s["place"]["id"] for t in stops[i + 1:])


def test_an_undated_stop_keeps_its_own_record_order(index):
    # S1, MNR 222: Berlin, the card's depot Wiesentheid, then the collecting point once (card and notice), then Paris.
    assert numbered(index.work(MNR222)) == [(1, "berlin"), (2, "wiesentheid"), (3, "ccp-munich"), (4, "paris")]
    ccp = next(s for s in index.work(MNR222)["stops"] if s["n"] == 3)
    assert {q["record_id"] for q in ccp["quotes"]} == {MNR222, CARD222}
    # S1, MNR 389: Carinhall, Berchtesgaden (the notice and the card's undated depot), the collecting point, Paris.
    assert numbered(index.work(MNR389)) == [(1, "carinhall"), (2, "berchtesgaden"), (3, "ccp-munich"), (4, "paris")]
    # The year map's trail follows the same order as the page.
    assert [s.place for s in index.work_of(MNR389).trail] == ["carinhall", "berchtesgaden", "berchtesgaden", "ccp-munich", "ccp-munich", "paris"]


def test_an_undated_step_follows_the_last_placed_step_its_record_dates_before_it(index):
    # R2, MNR 54: Berlin 1941, a sentence that looks back to 1940, then "lors de la débâcle … Berchtesgaden": no trip back.
    assert numbered(index.work(MNR54)) == [(1, "berlin"), (2, "berchtesgaden"), (3, "ccp-munich")]
    assert [s.place for s in index.work_of(MNR54).trail][:3] == ["berlin", "berchtesgaden", "berchtesgaden"]


def test_an_undated_row_is_kept_after_the_latest_year_reached_not_a_misread_or_a_look_back(index):
    places = index.data()["places"]

    def row(step, place, year=None, words=None):
        return {"record_id": "notice:X", "step": step, "status": "placed" if place else "none", "place_id": place, "y0": year, "y1": year,
                "date_how": "stated" if year else None, "stated_from": year, "stated_to": year, "words": words or f"sentence {step}"}
    order = lambda rows: [r["step"] for r in WK.order_work([("notice:X", rows)], places, 2026)]
    # MNR 436: a year past the record's next dated placed row (1990, before Munich 1939) is passed over.
    assert order([row(0, None, 1990), row(1, "munich", 1939), row(2, "berchtesgaden"), row(3, "ccp-munich", 1945)]) == [1, 2, 3, 0]
    # MNR 893: "actuellement conservé au Louvre" stays after the 1952 attribution, past a research note "en 2023" about 1947.
    assert order([row(0, "paris", 1944), row(1, "louvre", 1952), row(2, None, 1964), row(3, "louvre"), row(4, None, 1947)]) == [0, 4, 1, 2, 3]


def test_to_today_runs_only_where_the_records_date_nothing_between(index):
    # R3, MNR 130: Paris 1920, a 1941 sale and a 1948 return that name no place, the Louvre 1950 (paperwork), a 1969
    # deposit that names no place, then held now at the Louvre: the map says "now", never "1920 to today" or "1950 to today".
    page = index.work(MNR130)
    held = [s for s in page["stops"] if s["now"]]
    assert len(held) == 1 and held[0]["since"] is None and held[0]["since_n"] is None
    assert numbered(page) == [(1, "paris"), (2, "louvre"), (3, "louvre")]          # "actuellement conservé" after the 1969 deposit


def test_a_year_stated_before_the_museum_opened_is_not_a_dated_stop_there(index):
    # Minor 1, Joconde M0457000348: "Musée du Louvre … INV 1593", read by the export as 1593, before the Louvre opened (1793).
    assert at(index, INV, 1950) is None and at(index, INV, 2013) is None
    assert at(index, INV, 2020) == ("nimes", "museum")
    louvre = next(s for s in index.work(INV)["stops"] if s["n"] == 1)
    assert louvre["year"] is None and louvre["year_words"] is None and louvre["early"] == {"year": 1593, "opened": 1793}
    assert WK.early_year({"status": "placed", "date_how": "stated", "place_id": "louvre", "stated_from": 1800, "y0": 1800}, {"louvre": 1793}) is None


def test_a_year_before_the_museum_opened_stays_where_that_museum_holds_the_work_now(index):
    # The guard reaches only museums that do not hold the work now. A gift to the museum that holds it, four years before
    # the museum opened (as the Walters' 1931 bequest, opened 1934), is the museum's own year: the stop keeps it, with no
    # note, and places the work there from the opening year; before that the work stays at its earlier stop.
    assert at(index, NGA2, 1938) == ("washington", "dated") and at(index, NGA2, 1941) == ("nga", "dated")
    gift = next(s for s in index.work(NGA2)["stops"] if s["n"] == 2)
    assert gift["place"]["id"] == "nga" and gift["now"] and gift["year"] == 1937 and gift["early"] is None
    row = {"status": "placed", "date_how": "stated", "place_id": "louvre", "stated_from": 1593, "y0": 1593}
    assert WK.early_year(row, {"louvre": 1793}) == 1593 and WK.early_year(row, {"louvre": 1793}, {"louvre"}) is None


def test_a_step_at_the_museum_that_holds_a_work_never_starts_before_it_acquired_it(index):
    # Review round 3, S1. Getty: "Oliver H. Payne; 1917 - 2014; sold ... for the J. Paul Getty Museum".
    assert at(index, GETTY, 1975) == ("new-york", "dated") and at(index, GETTY, 2013) == ("new-york", "dated")
    assert at(index, GETTY, 2014)[0] == "getty"
    page = index.work(GETTY)
    last = next(s for s in reversed(page["stops"]) if s["n"] is not None)
    assert last["place"]["id"] == "getty" and last["now"] and last["year"] == 2014 and last["year_words"] == "Acquired 2014" and last["since"] == 2014
    assert last["acquired"] == {"written": "1917 to 2014", "year": 2014}
    assert not any(s["year"] == 1917 and s["place"]["id"] == "getty" for s in page["stops"] if s["n"] is not None)
    # AIC 14650: three steps at the museum (1896, 1899 misread; a 1933 bequest), acquired 1940: all start at 1940.
    assert at(index, AIC14650, 1939)[0] == "chicago" and at(index, AIC14650, 1940)[0] == "aic"
    assert next(s for s in reversed(index.work(AIC14650)["stops"]) if s["n"] is not None)["since"] == 1940
    # AIC 68395: Kate Brewster's life dates read as the range; the museum comes after Chicago 1930, not before it.
    assert at(index, AIC68395, 1940) == ("chicago", "dated") and at(index, AIC68395, 1950)[0] == "aic"
    assert [s["place"]["id"] for s in index.work(AIC68395)["stops"] if s["n"] is not None] == ["chicago", "aic"]
    # Orsay: "à partir de 1910 ... Misia Sert"; the State accepted it in 2007.
    assert at(index, MISIA, 1990) is None and at(index, MISIA, 2007)[0] == "orsay"


def test_a_bequest_in_the_museums_own_acquisition_year_keeps_it_and_shows_from_the_opening(index):
    # The Walters' bequests of 1931: "Acquired 1931", the museum opened in 1934. Nothing moves, and no note is written.
    assert at(index, WALTERS, 1933) is None and at(index, WALTERS, 1934)[0] == "walters"
    last = next(s for s in reversed(index.work(WALTERS)["stops"]) if s["n"] is not None)
    assert last["year"] == 1931 and last["acquired"] is None and last["early"] is None and last["since"] == 1931


def test_a_town_placed_holder_keeps_a_sale_there_and_runs_to_today_from_its_acquisition(index):
    assert at(index, "museum:joconde:town1", 1960) == ("bordeaux", "dated")
    last = next(s for s in reversed(index.work("museum:joconde:town1")["stops"]) if s["n"] is not None)
    assert last["year"] == 1957 and last["acquired"] is None and last["since"] == 1967


@pytest.mark.parametrize("rid,first,also,year", [(AIC16257, "london", ["paris", "new-york"], 1906), (NGA52167, "paris", ["new-york", "london"], None),
                                                 ("museum:cleveland:deering", "chicago", ["miami"], 1910), ("museum:nga:josefowitz", "geneva", ["new-york"], 1975)])
def test_one_sentence_listing_places_is_one_stop_with_no_line_among_them(index, rid, first, also, year):
    page = index.work(rid)
    one = next(s for s in page["stops"] if s["n"] == 1)
    assert one["place"]["id"] == first and [p["id"] for p in one["also"]] == also and one["year"] == year
    assert not any(line["from"] == 1 and line["to"] == 1 for line in page["lines"])
    assert all(line["from"] != line["to"] for line in page["lines"])
    # The year map counts the work once, at the first place the sentence names.
    y = year or 1922
    assert at(index, rid, y)[0] == first


def test_a_list_of_places_counts_the_work_at_one_place_in_the_year_table(index):
    d = index.data()
    cells = d["years"][1906 - WK.TIME_MIN]
    assert sum(1 for w in d["works"] if w.records == (AIC16257,)) == 1
    work = index.work_of(AIC16257)
    assert [s.place for s in work.trail if s.listed] == ["paris", "new-york"]
    assert cells["london"][0] >= 1


def test_a_list_of_places_is_neither_before_nor_next_of_itself_on_a_place_page(index):
    # Miami and Geneva are named by one work each, in a list with one other place and nothing else on the trail.
    assert index.place("miami", 1910, 0, 24)["before"]["n"] == 0
    assert index.place("geneva", 1975, 0, 24)["next"]["n"] == 0


@pytest.mark.parametrize("rid", ["museum:rijks:then", "notice:puis", "museum:rijks:dates"])
def test_a_sentence_that_states_a_sequence_stays_separate_stops(index, rid):
    stops = [s for s in index.work(rid)["stops"] if s["n"] is not None]
    assert [s["place"]["id"] for s in stops] == ["paris", "london"] and all(not s["also"] for s in stops)
    assert len(index.work(rid)["lines"]) == 1


def test_a_list_whose_first_place_had_not_opened_counts_at_the_next_place(index):
    assert at(index, "museum:joconde:vieux", 1943) == ("paris", "dated")


def test_a_list_of_places_keeps_its_own_date_after_a_stop_at_its_first_place(index):
    stops = [s for s in index.work("museum:aic:headed")["stops"] if s["n"] is not None]
    assert [(s["year"], s["place"]["id"], [p["id"] for p in s["also"]]) for s in stops] == [(1929, "new-york", []), (1930, "new-york", ["chicago"])]


def test_a_line_between_two_places_of_one_sentence_is_never_solid_without_then(index):
    # Two dates a year apart in one sentence: two stops, but no "then", so the records do not follow it stop to stop.
    assert [line["solid"] for line in index.work("museum:rijks:close")["lines"]] == [False]


@pytest.mark.parametrize("rid,first,buyer,year", [("notice:MNR00349x", "paris", "berlin", 1940), ("museum:aic:23700", "paris", "new-york", 1924)])
def test_a_sale_from_one_place_to_another_is_not_a_list_and_counts_at_the_buyer(index, rid, first, buyer, year):
    stops = [s for s in index.work(rid)["stops"] if s["n"] is not None]
    assert [s["place"]["id"] for s in stops] == [first, buyer] and all(not s["also"] for s in stops)
    assert at(index, rid, year) == (buyer, "dated")
    assert [line["kind"] if "kind" in line else line["why"] for line in index.work(rid)["lines"]] == ["line"]


@pytest.mark.parametrize("gap,ordered", [(", with a half-share owned by Knoedler, ", False), (" and ", False), (") and (Paul Rosenberg and Co., ", False), (", ", False), (" à ", False), (", for 3,000 francs, ", False),
                                         (", par Karl Haberstock, ", True), (", to Patrick M. Sweeney, ", True), (", à Lange Krüger, ", True), (") by Lessing J. Rosenwald [1891-1979], ", True), (". Henry Reinhardt, dealer, ", True), (", Dec. 1906, ", False), (") and (P. & D. Colnaghi, ", False), (" au ", True), (", Mr. and Mrs. Worcester, ", False)])
def test_what_stands_between_two_places_says_whether_they_are_a_list(gap, ordered):
    assert WK.states_order(gap) is ordered


def test_a_semicolon_inside_brackets_states_no_transfer(index):
    page = index.work("museum:nga:81")
    stops = [s for s in page["stops"] if s["n"] is not None]
    assert [(s["place"]["id"], [p["id"] for p in s["also"]]) for s in stops] == [("berlin", ["london", "new-york"]), ("pittsburgh", ["washington"])]
    assert [(line["from"], line["to"]) for line in page["lines"]] == [(1, 2)]
    assert at(index, "museum:nga:81", 1931)[0] == "pittsburgh"
    assert WK.states_order("; P. & D. Colnaghi & Co., ", 1) is False and WK.states_order("; P. & D. Colnaghi & Co., ") is True


def test_a_semicolon_outside_brackets_keeps_two_owners_separate(index):
    stops = [s for s in index.work("museum:cleveland:121262")["stops"] if s["n"] is not None]
    assert [(s["place"]["id"], s["also"]) for s in stops] == [("london", []), ("new-york", [])]


def test_a_step_with_only_a_last_year_reads_by_that_year(index):
    only = next(s for s in index.work("museum:nga:by")["stops"] if s["n"] == 1)
    assert only["year_words"] == "by 1922" and only["span"] == [None, 1922] and only["year"] is None


def test_two_museums_are_never_one_held_place(index):
    # Minor 2, MNR 165: attributed to the Louvre in 1950, held now at Orsay 0.7 km away: the Louvre step places nothing.
    louvre = next(s for s in index.work_of(MNR165).trail if s.place == "louvre")
    assert louvre.holds is False and at(index, MNR165, 1960) is None and at(index, MNR165, 2026) == ("orsay", "museum")
    assert numbered(index.work(MNR165)) == [(1, "louvre"), (2, "orsay")]
    places = index.data()["places"]
    assert WK.same_held_place(places["louvre"], places["paris"]) and not WK.same_held_place(places["louvre"], places["orsay"])


def test_a_museum_counts_with_the_town_its_name_names(index):
    # Minor 5: "Cleveland Museum of Art", 6 km from Cleveland's point, is Cleveland in a place's lists, as Paris's museums are Paris.
    assert index.data()["towns"]["cleveland-museum"] == "cleveland" and index.data()["towns"]["orsay"] == "paris"
    # A place page's "went to" rows are exact places since 2026-11-10: a museum folded into its town on one page only made
    # "A went to B" and "B came from A" two numbers. The town of a museum is still known (above).
    nxt = {p["id"]: p for p in index.place("new-york", 1946, 0, 24)["next"]["places"]}
    assert sum(nxt[p]["n"] for p in ("cleveland", "cleveland-museum") if p in nxt) == 2 and all(p["included"] == [] for p in nxt.values())


def test_a_place_counts_its_works_and_where_they_were_before_and_went_next(index):
    d = index.place("aussee", 1944, 0, 24)
    assert d["here"]["rule"] >= 2
    assert d["depot"]["frame"] is True and d["depot"]["undated"] is True
    assert {p["id"]: p["n"] for p in d["next"]["places"]}["ccp-munich"] >= 3
    assert d["before"]["from"]["notice"] >= 2
    files = [w["picture"]["file"] for w in d["works"] if w["picture"]]
    assert len(files) == len(set(files)) == d["pictured"]       # S4: one picture file once (card:500 and card:501 both show Q8562's)
    assert sum(1 for w in d["works"] if w["picture"] and w["picture"]["record"] == "wikidata:Q8562") == 1


def test_a_city_a_card_names_as_a_depot_keeps_its_own_opening(index):
    # S3: one card names Paris as its depot; Paris is a town most of whose works no card puts there.
    d = index.place("paris", 1943, 0, 24)
    assert d["depot"]["cards"] == 1 and d["depot"]["frame"] is False
    assert index.place("aussee", 1943, 0, 24)["depot"]["frame"] is True


def test_a_place_map_draws_capped_lines_to_its_region_and_names_far_places_in_words(index):
    # B1, the named cases: Paris and the Munich collecting point. No line is wider than the cap, the map's largest line gets
    # the cap, both sides share one scale, and a place across an ocean is in the words, not drawn.
    for pid in ("paris", "ccp-munich"):
        d = index.place(pid, 1946, 0, 24)
        drawn = [p for side in ("before", "next") for p in d[side]["places"] if p["drawn"]]
        assert drawn and max(p["w"] for p in drawn) == WK.FLOW_MAX_W and min(p["w"] for p in drawn) >= WK.FLOW_MIN_W
        assert all(p["w"] <= WK.FLOW_MAX_W for side in ("before", "next") for p in d[side]["places"])
        assert all(len([p for p in d[side]["places"] if p["drawn"]]) <= WK.FLOW_MOST for side in ("before", "next"))
        top = max(p["n"] for p in drawn)
        assert all(p["w"] == round(WK.FLOW_MIN_W + (WK.FLOW_MAX_W - WK.FLOW_MIN_W) * (p["n"] / top) ** .5, 2) for p in drawn)
    paris_next = {p["id"]: p for p in index.place("paris", 1946, 0, 24)["next"]["places"]}
    assert paris_next["new-york"]["drawn"] is False and paris_next["new-york"]["far"] is True and paris_next["new-york"]["w"] == 0
    assert any(p["drawn"] for p in index.place("ccp-munich", 1946, 0, 24)["before"]["places"])


def test_one_mark_per_finding_at_the_last_place_its_records_name_with_the_work_own_picture(index):
    d = index.findings([{"id": "number-MNR00234"}, {"id": "artist-Q8562"}])
    mnr = d["marks"]["number-MNR00234"]
    assert mnr["place"] == "brest" and mnr["stopped"] is False
    assert mnr["picture"]["record"] == "wikidata:Q66317305"
    artist = d["marks"]["artist-Q8562"]
    assert artist["place"] == "ccp-munich" and artist["stopped"] is True
    assert artist["picture"]["record"] == "wikidata:Q8562"      # a Wikidata item names no place: its own image


def test_the_routes_answer_and_a_missing_map_is_a_404(tmp_path):
    build(tmp_path)
    c = client(tmp_path)
    assert c.get("/api/atlas/provenance/works/year?year=1944").json()["placed"]["rule"] >= 2
    assert c.get("/api/atlas/provenance/works/year?year=1899").status_code == 422
    assert c.get(f"/api/atlas/provenance/works/work/{BOUDIN}").json()["id"] == BOUDIN
    assert c.get("/api/atlas/provenance/works/work/card:nope").status_code == 404
    assert c.get("/api/atlas/provenance/works/place/aussee?year=1944").json()["depot"]["frame"] is True
    assert c.get("/api/atlas/provenance/works/place/nowhere?year=1944").status_code == 404
    years = c.get("/api/atlas/provenance/works/years").json()
    assert years["from"] == 1900 and any(y["year"] == 1943 for y in years["dated"])
    opening = {m["id"]: m for m in c.get("/api/atlas/provenance/works/opening").json()["museums"]}
    assert opening["orsay"]["year"] == 1986 and opening["nga"]["year"] == 1941 and opening["nga"]["how"] == "opened"
    assert c.get("/api/atlas/provenance/works/findings").json()["marks"] == {}
    (tmp_path / "places.sqlite").unlink()
    assert client(tmp_path).get("/api/atlas/provenance/works/year?year=1943").status_code == 404


def test_every_museum_on_the_list_has_a_year_from_wikidata_saying_what_it_is():
    opened = WK.opening_years()
    assert opened["orsay"]["year"] == 1986 and opened["orsay"]["how"] == "opened" and "Q23402" in opened["orsay"]["source"]
    assert opened["nga"]["year"] == 1941 and opened["nga"]["how"] == "opened" and "P1619" in opened["nga"]["source"]
    assert opened["cleveland-museum"]["year"] == 1916 and "P1619" in opened["cleveland-museum"]["source"]
    assert opened["conde"]["year"] == 1898 and opened["conde"]["how"] == "founded" and "Q1236032" in opened["conde"]["source"]   # the Musée Condé's own item
    assert {k for k, v in opened.items() if v["how"] == "building"} == {"versailles", "compiegne", "malmaison"}
    assert {v["how"] for v in opened.values()} == {"opened", "founded", "building"}
    import yaml
    museums = [p for p in yaml.safe_load(WK.GAZETTEER.read_text(encoding="utf-8"))["places"] if p["kind"] == "museum"]
    assert {p["id"] for p in museums} - set(opened) == {"fontainebleau"}
    assert all("Wikidata Q" in opened[p["id"]]["source"] and "(P" in opened[p["id"]]["source"] for p in museums if p["id"] in opened)


def test_the_year_table_is_where_each_work_is_for_every_year(index):
    d = index.data()
    for year in range(WK.TIME_MIN, d["now"] + 1):
        counted = collections.Counter()
        for work in d["works"]:
            found = WK.position(work.trail, year, d["opened"], WK.closing_run(work.trail, d["collecting"]))
            if found:
                counted[(found[0].place, found[1])] += 1
        table = {(pid, k): n for pid, cells in d["years"][year - WK.TIME_MIN].items() for k, n in zip((*WK.KINDS, "stopped"), cells) if n}
        assert table == dict(counted), year


def test_the_findings_list_reads_the_findings_file_only(tmp_path):
    # S7: the list keeps the export's own pictures and never waits for, or fails with, the works on the map.
    build(tmp_path)
    finding = {"id": "number-MNR00234", "check": "mnr-number-agrees", "artifact": "MNR00234", "title": "Portrait du prince Adalbert de Prusse", "artist": "KRUGER Franz",
               "summary": "The notice reads Munich number 1758. Wikidata states 769 for the same MNR record.",
               "sides": [{"label": "Wikidata", "images": [{"file": "d257fa29f449b5785439a2a8.jpg", "rights": "r", "source": "s", "caption": "Portrait d'amiral"}]}]}
    bundle = {"format": 1, "generation": "g", "exported_at": "x", "lead": "l", "hand_read": "h", "machine_reading": "m", "photo_link_label": "p", "records": [],
              "checks": [{"key": "mnr-number-agrees", "slug": "number", "name": "Munich number", "caution": "c", "decided": 1, "asked": 1}],
              "findings": [finding], "artifacts": [{"id": "MNR00234", "checks": [], "findings": ["number-MNR00234"]}], "photo_links": []}
    (tmp_path / "findings.json").write_text(json.dumps(bundle), encoding="utf-8")
    db = sqlite3.connect(tmp_path / "places.sqlite")
    db.execute("insert into stops(record_id,step,layer,status,place_id,field,how,together) values('card:x',0,'depot','placed','atlantis','Depot','field',0)")
    db.commit()
    db.close()
    c = client(tmp_path)
    broken = c.get("/api/atlas/provenance/works/year?year=1943")
    assert broken.status_code == 500 and "atlantis" in broken.json()["detail"]      # the works cannot be read: a stop names no listed place
    row = c.get("/api/atlas/provenance/findings").json()["items"][0]
    assert row["image"]["file"] == "d257fa29f449b5785439a2a8.jpg"


def test_a_works_answer_carries_the_checked_differences_between_its_records_and_not_a_gap(tmp_path):
    # The page's one red: a finding that two of a work's records differ, in the finding's own sentence. A gap in one
    # record's dates is a finding of another kind and is not shown as a difference. A finding about another notice,
    # which shares a Wikidata item with this work, is shown on that notice's page, not here.
    build(tmp_path)
    said = "The notice reads Munich number 1758. Wikidata states 769 for the same MNR record."
    differs = {"id": "number-MNR00234", "check": "mnr-number-agrees", "artifact": "MNR00234", "title": "t", "artist": "a", "summary": said, "sides": []}
    gap = {"id": "gap-MNR00234", "check": "war-gap", "artifact": "MNR00234", "title": "t", "artist": "a", "summary": "The history gives no firm date between 1937 and 1958.", "sides": []}
    other = {"id": "number-MNR09999", "check": "mnr-number-agrees", "artifact": "MNR09999", "title": "t", "artist": "a", "summary": "The notice reads Munich number 9356. Wikidata states 9358 for the same MNR record.", "sides": []}
    bundle = {"format": 1, "generation": "g", "exported_at": "x", "lead": "l", "hand_read": "h", "machine_reading": "m", "photo_link_label": "p", "records": [],
              "checks": [{"key": "mnr-number-agrees", "slug": "number", "name": "Munich number on French notices", "caution": "c", "decided": 1, "asked": 1},
                         {"key": "war-gap", "slug": "war-gap", "name": "A gap in the dates", "caution": "c", "decided": 1, "asked": 1}],
              "findings": [differs, gap, other], "artifacts": [{"id": "MNR00234", "checks": [], "findings": ["number-MNR00234", "gap-MNR00234"]}, {"id": "MNR09999", "checks": [], "findings": ["number-MNR09999"]}], "photo_links": []}
    (tmp_path / "findings.json").write_text(json.dumps(bundle), encoding="utf-8")
    db = sqlite3.connect(tmp_path / "records.sqlite")
    db.execute("insert into finding_records values('gap-MNR00234', ?, 0)", (NOTICE,))
    db.executemany("insert into finding_records values('number-MNR09999', ?, ?)", [("notice:MNR09999", 0), ("wikidata:Q66317305", 1)])
    db.commit()
    db.close()
    c = client(tmp_path)
    assert c.get(f"/api/atlas/provenance/works/work/{NOTICE}").json()["differences"] == [
        {"id": "number-MNR00234", "check": "mnr-number-agrees", "name": "Munich number on French notices", "summary": said}]
    assert c.get(f"/api/atlas/provenance/works/work/{BOUDIN}").json()["differences"] == []


def test_a_listed_work_says_what_differs_in_the_work_pages_own_sentence(tmp_path):
    # The Works list under the filter by difference: each row's line is a sentence the work page gives, never one composed.
    build(tmp_path)
    said = "The notice reads Munich number 1758. Wikidata states 769 for the same MNR record."
    differs = {"id": "number-MNR00234", "check": "mnr-number-agrees", "artifact": "MNR00234", "title": "t", "artist": "a", "summary": said, "sides": []}
    bundle = {"format": 1, "generation": "g", "exported_at": "x", "lead": "l", "hand_read": "h", "machine_reading": "m", "photo_link_label": "p", "records": [],
              "checks": [{"key": "mnr-number-agrees", "slug": "number", "name": "Munich number on French notices", "caution": "c", "decided": 1, "asked": 1}],
              "findings": [differs], "artifacts": [{"id": "MNR00234", "checks": [], "findings": ["number-MNR00234"]}], "photo_links": []}
    (tmp_path / "findings.json").write_text(json.dumps(bundle), encoding="utf-8")
    c = client(tmp_path)
    page = [d["summary"] for d in c.get(f"/api/atlas/provenance/works/work/{NOTICE}").json()["differences"]]
    for query in ("differ=1", "differs=mnr-number-agrees"):
        answer = c.get(f"/api/atlas/provenance/works/filter?{query}&limit=200").json()
        row = next(i for i in answer["works"]["items"] if NOTICE in i["records"])
        assert [d["text"] for d in row["differs"]] == page == [said], query
        assert row["differs"][0]["check"] == "mnr-number-agrees" and row["differs_more"] == 0
    # The counts beside the kinds are there before one is chosen.
    assert c.get("/api/atlas/provenance/works/filter?limit=1").json()["facets"]["differs"]["mnr-number-agrees"] == answer["located"]
    assert c.get("/api/atlas/provenance/works/filter?differs=war-gap").status_code == 422
    lines = list(csv.reader(io.StringIO(c.get("/api/atlas/provenance/works/filter.csv?differs=mnr-number-agrees").text)))
    assert lines[0][-1] == "differences" and any(said in r[-1] for r in lines[1:])


def test_the_reader_pages_say_so_when_the_translations_file_is_missing(tmp_path):
    build(tmp_path)
    (tmp_path / "findings.json").write_text(json.dumps({"format": 1, "generation": "g", "exported_at": "x", "lead": "l", "hand_read": "h", "machine_reading": "m", "photo_link_label": "p", "records": [], "checks": [], "findings": [], "artifacts": [], "photo_links": []}), encoding="utf-8")
    (tmp_path / "translations-en.json").unlink()
    c = client(tmp_path)
    for url in ("/api/atlas/provenance/works/year?year=1943", f"/api/atlas/provenance/works/work/{BOUDIN}"):
        got = c.get(url)
        assert got.status_code == 500 and "translations-en.json" in got.json()["detail"]


def _production_app(tmp_path):
    return AP.create_app(edge=EdgeSettings(), findings=PF.Settings(tmp_path), provenance_chat=APIRouter())


def test_on_the_production_start_up_path_a_request_waits_for_the_works_the_start_up_thread_reads(tmp_path, monkeypatch):
    build(tmp_path)
    entered, release, built = threading.Event(), threading.Event(), []
    real = WK.WorkIndex._build

    def slow(self):
        entered.set()
        release.wait(10)
        built.append(threading.current_thread().name)
        return real(self)
    monkeypatch.setattr(WK.WorkIndex, "_build", slow)
    with TestClient(_production_app(tmp_path)) as c:
        assert entered.wait(10)                          # the start-up thread is reading the works
        answer = {}
        asking = threading.Thread(target=lambda: answer.setdefault("r", c.get("/api/atlas/provenance/works/year?year=1944")))
        asking.start()
        time.sleep(0.3)
        assert asking.is_alive() and not built          # the request waits for that read, it does not start another
        release.set()
        asking.join(20)
        assert answer["r"].status_code == 200 and answer["r"].json()["works"] > 0
        assert built == ["verso-works"]


def test_on_the_production_start_up_path_a_failed_read_is_remembered_and_not_retried(tmp_path, monkeypatch):
    build(tmp_path)
    calls = []

    def broken(self):
        calls.append(threading.current_thread().name)
        raise WK.WorksError("a stop names a place the places file does not hold: atlantis")
    monkeypatch.setattr(WK.WorkIndex, "_build", broken)
    with TestClient(_production_app(tmp_path)) as c:
        for _ in range(100):
            if calls:
                break
            time.sleep(0.05)
        answers = [c.get("/api/atlas/provenance/works/year?year=1944"), c.get("/api/atlas/provenance/works/place/aussee?year=1944"), c.get(f"/api/atlas/provenance/works/work/{BOUDIN}")]
        assert {a.status_code for a in answers} == {500} and all("atlantis" in a.json()["detail"] for a in answers)
        assert calls == ["verso-works"]                   # read once, by the start-up thread; every request answers with the reason
        assert c.get("/api/atlas/provenance/findings").status_code == 200       # the findings list does not need the works


def assert_every_pair_reads_the_same_from_both_ends(index):
    """ "A went to B" on A's page is "B came from A" on B's page, for every pair of places; and no place sends on more
    works than the records place there. Returns the number of pairs held."""
    d = index.data()
    went, came = {}, {}
    for pid in d["places"]:
        page = index.place(pid, d["now"], 0, 1)
        for row in page["next"]["places"]:
            went[(pid, row["id"])] = row["n"]
            assert row["n"] <= page["named"], (pid, row["id"])
        for row in page["before"]["places"]:
            came[(row["id"], pid)] = row["n"]
            assert row["n"] <= page["named"], (row["id"], pid)
    assert went == came
    return len(went)


def test_a_pair_of_places_reads_the_same_from_both_ends(index):
    assert assert_every_pair_reads_the_same_from_both_ends(index) > 3


def test_a_place_counts_the_works_a_record_places_there_with_or_without_a_year(index):
    # Neuschwanstein, 2026-11-10: 176 cards name it in their Depot field and carry no arrival date, so the export gives
    # the step no years. The page and the filter still count the work there; no year's count changes.
    finder = index.finder()
    for pid in index.data()["places"]:
        page = index.place(pid, index.data()["now"], 0, 1)
        if pid in finder.place_at or page["named"]:
            assert finder.answer(FL.Filter(place=pid), "title", False, 0, 1)["located"] == page["named"], pid


def test_a_broken_findings_file_leaves_the_plain_list_and_map_answering(tmp_path):
    # Review 118, finding 3: with no difference filter chosen, the list and the map answer without the counts beside
    # the kinds of difference; with one chosen, the failure is the answer.
    build(tmp_path)
    (tmp_path / "findings.json").write_text("not json", encoding="utf-8")
    c = client(tmp_path)
    plain = c.get("/api/atlas/provenance/works/filter?limit=1")
    assert plain.status_code == 200 and plain.json()["facets"]["differs"] == {} and plain.json()["works"]["total"] > 0
    assert c.get("/api/atlas/provenance/works/view").status_code == 200
    assert c.get("/api/atlas/provenance/works/filter.csv").status_code == 200
    for query in ("differ=1", "differs=mnr-number-agrees"):
        chosen = c.get(f"/api/atlas/provenance/works/filter?{query}")
        assert chosen.status_code == 500 and "findings" in chosen.json()["detail"], query


def test_an_unknown_place_or_sale_is_refused_by_every_works_route(tmp_path):
    # Review 118, finding 5: never an empty answer in silence.
    build(tmp_path)
    c = client(tmp_path)
    for route in ("filter", "view", "filter.csv"):
        for query, said in (("place=nowhere", "No such place."), ("sale=sale:NOPE", "No such sale.")):
            got = c.get(f"/api/atlas/provenance/works/{route}?{query}")
            assert got.status_code == 422 and got.json()["detail"] == said, (route, query)
    assert c.get("/api/atlas/provenance/works/filter.csv?table=places&place=nowhere").status_code == 422
    assert c.get("/api/atlas/provenance/works/filter?loose=maybe").status_code == 422
    assert c.get("/api/atlas/provenance/works/filter?loose=1").status_code == 200


def test_on_the_production_start_up_path_the_start_up_thread_reads_the_source_summary(tmp_path, monkeypatch):
    # Review 118, finding 6: the first visitor does not pay for the source summary, and a request that arrives while it
    # is read waits for that read rather than starting another.
    build(tmp_path)
    # The summary reads the search table, which this small fixture leaves out: add it, empty.
    db = sqlite3.connect(tmp_path / "records.sqlite")
    db.execute('create virtual table if not exists search using fts5(record_id unindexed, title, people, numbers, text, tokenize="unicode61 remove_diacritics 2")')
    db.commit()
    db.close()
    built = []
    real = WK.WorkIndex._build_catalog

    def counted(self):
        built.append(threading.current_thread().name)
        return real(self)
    monkeypatch.setattr(WK.WorkIndex, "_build_catalog", counted)
    with TestClient(_production_app(tmp_path)) as c:
        for _ in range(200):
            if built:
                break
            time.sleep(0.05)
        assert c.get("/api/atlas/provenance/works/config").status_code == 200
        assert built == ["verso-works"]


def test_a_field_value_that_is_not_text_is_printed_and_opens_no_record(tmp_path):
    # Review 118, nit 8: an export field holding a number, not text, gives the work page, not a 500.
    build(tmp_path)
    db = sqlite3.connect(tmp_path / "records.sqlite")
    record(db, "card:960", "card", "A card", None, source={"name": "National Archives", "ref": "Card 960", "series": ACC}, fields=[{"label": "Roll", "value": 12}])
    db.commit()
    db.close()
    records = W.RecordStore(tmp_path / "records.sqlite")
    index = WK.WorkIndex(PM.PlaceStore(tmp_path / "places.sqlite", records), records, opened=OPENED)
    fact = next(f for f in index.work("card:960")["file"]["records"][0]["facts"] if f["label"] == "Roll")
    assert fact["value"] == 12 and "record" not in fact


def test_a_record_that_places_nothing_joins_the_one_work_that_states_its_identifier(tmp_path):
    """ERR cards, Wikidata items, registry numbers and Munich photographs are added to a work by the identifier they
    state, and only where that is not a guess: one record of the kind states it, it leads to one work, a Wikidata item's
    artist agrees with the card's, and no two works are read as one."""
    build(tmp_path)
    places = sqlite3.connect(tmp_path / "places.sqlite")
    places.executemany(f"insert into stops({STOP_COLUMNS}) values({','.join('?' * 19)})",
                       [stop(c, 0, "depot", "aussee", "Aussee", "Depot: Aussee", "Depot", "field") for c in ("card:600", "card:799", "card:880", "card:881")])
    places.commit()
    places.close()
    db = sqlite3.connect(tmp_path / "records.sqlite")
    card(db, "card:880", "Still life with a nautilus cup", "Kalf, W")
    card(db, "card:881", "Portrait of a man", "Kalf, W")
    db.executemany("insert into numbers values(?,?,?,?,?,null)", [("munich", "880", "880/Aussee 12", "stated", "card:880"), ("munich", "881", "881/Aussee 13", "stated", "card:881")])
    db.commit()
    db.close()
    records = W.RecordStore(tmp_path / "records.sqlite")
    before = len(WK.WorkIndex(PM.PlaceStore(tmp_path / "places.sqlite", records), records, opened=OPENED).data()["works"])
    registry, registry880, entry = "wikidata-item:Q777~wd-registry:lostart:9", "wikidata-item:Q880~wd-registry:lostart:10", "wikidata-item:Q17493818"
    db = sqlite3.connect(tmp_path / "records.sqlite")
    record(db, "err-card:1", "err_card", "Stilleben", "W. Kalf", source={"name": "ERR Jeu de Paume database", "ref": "Card 1"})
    record(db, "err-card:2", "err_card", "Hafen", None, source={"name": "ERR Jeu de Paume database", "ref": "Card 2"})
    record(db, "err-card:3", "err_card", "Hafen von Antwerpen", None, source={"name": "ERR Jeu de Paume database", "ref": "Card 3"})
    record(db, "err-card:9", "err_card", "Landschaft", None, source={"name": "ERR Jeu de Paume database", "ref": "Card 9"})
    record(db, "err-card:10", "err_card", "Kiste", None, source={"name": "ERR Jeu de Paume database", "ref": "Card 10"})
    record(db, "wikidata:Q880", "wikidata", "Stilleven met nautilusbeker", "Willem Kalf", thumb=image("10", "Stilleven"), source={"name": "Wikidata", "ref": "Q880"})
    record(db, "wikidata:Q881", "wikidata", "Bildnis eines Mannes", "Rembrandt", source={"name": "Wikidata", "ref": "Q881"})
    record(db, registry, "wikidata_registry", "Wikidata item Q777, lostart number 9", None, source={"name": "Wikidata", "ref": "Q777, lostart 9"})
    record(db, registry880, "wikidata_registry", "Wikidata item Q880, lostart number 10", None, source={"name": "Wikidata", "ref": "Q880, lostart 10"})
    record(db, entry, "wikidata_entry", "harbour of Antwerpen", None, source={"name": "Wikidata", "ref": "Q17493818"})
    # Two Munich photographs filed under number 77, one under a number no card carries, one under a range.
    for naid, held in (("70", image("8", "front")), ("71", None), ("72", image("9", "elsewhere")), ("73", None)):
        record(db, f"photo:naid-{naid}", "photo", f"Munich photograph {naid}", None, thumb=held, source={"name": "National Archives", "ref": naid})
    db.executemany("insert into numbers values(?,?,?,?,?,null)", [
        ("munich", "77", "77", "stated", "photo:naid-70"), ("munich", "77", "77", "stated", "photo:naid-71"), ("munich", "999999", "999999", "stated", "photo:naid-72"),
        ("munich", "77", "77-79", "stated", "photo:naid-73"),
        ("munich", "77", "77", "stated", "err-card:1"), ("wikidata", "q777", "Q777", "stated", "wikidata:Q777"), ("wikidata", "q777", "Q777", "stated", registry),
        # An item whose artist the card names, stating the card's number; its registry number; a painting record of an item already on a work.
        ("munich", "880", "880", "stated", "wikidata:Q880"), ("wikidata", "q880", "Q880", "stated", "wikidata:Q880"), ("wikidata", "q880", "Q880", "stated", registry880),
        ("wikidata", "q17493818", "Q17493818", "stated", "wikidata:Q17493818"), ("wikidata", "q17493818", "Q17493818", "stated", entry),
        # Two ERR cards state the number of one property card: neither joins it.
        ("munich", "4833", "4833", "stated", "err-card:2"), ("munich", "4833", "4833", "stated", "err-card:3"),
        # One ERR card states an MNR number (the notice's work) and the Munich number of another work: it stays with the first.
        ("mnr", "188", "MNR 188", "stated", "err-card:9"), ("munich", "2399", "2399", "stated", "err-card:9"),
        # An item that states a card's number, and a check has found that its artist is not the card's.
        ("munich", "881", "881", "stated", "wikidata:Q881"),
        # A number field that is a note, not a number, joins nothing.
        ("munich", "880", "Kiste 880, Nr. 4", "stated", "err-card:10")])
    db.executemany("insert into finding_records values(?,?,?)", [("artist-Q881", "wikidata:Q881", 0), ("artist-Q881", "card:881", 1)])
    db.execute("create table if not exists search(record_id, title, people, numbers, text)")      # the catalogue reads the names from it
    db.commit()
    db.close()
    records = W.RecordStore(tmp_path / "records.sqlite")
    index = WK.WorkIndex(PM.PlaceStore(tmp_path / "places.sqlite", records), records, opened=OPENED)
    data = index.data()
    assert len(data["works"]) == before                                     # a join adds records to works; it makes and merges none
    still = index.work_of("card:799")
    # The kinds that place a work first (in their usual order), then the records added. The Wikidata item states number
    # 77 and no check has found it to differ from the card, so it is on the work, and its registry number with it.
    assert still.records == ("card:799", "photo:naid-70", "photo:naid-71", "wikidata:Q777", "err-card:1", registry)
    # The work keeps its main record. Its picture is the photograph the archive files under its number; the item, whose
    # artist is not the card's, lends none.
    assert still.main == "card:799" and still.picture["record"] == "photo:naid-70"
    # An item a check found to differ from its card stays a finding to read, not a record of the work.
    assert index.work_of("card:881").records == ("card:881",) and index.work_of("wikidata:Q881") is None
    assert index.work_of("photo:naid-72") is None and index.work_of("photo:naid-73") is None      # no such card; a range is no number
    reasons = {(r["a"], r["b"]): r["why"] for r in index._reasons(still)}
    assert reasons[("card:799", "err-card:1")] == "The ERR card states Munich number 77, which the property card carries."
    assert reasons[("card:799", "photo:naid-70")] == "The photograph is filed under reference number 260-MP-77, the Munich number the property card carries."
    # An item whose artist agrees joins its card, and its registry number follows the item. The card is still the main record.
    kalf = index.work_of("card:880")
    assert kalf.records == ("card:880", "wikidata:Q880", registry880) and kalf.main == "card:880"
    assert index.work_of("err-card:10") is None
    whys = {frozenset((r["a"], r["b"])): r["why"] for r in index._reasons(kalf)}
    assert whys[frozenset(("card:880", "wikidata:Q880"))] == "The Wikidata item states Munich number 880, which the property card carries."
    assert whys[frozenset(("wikidata:Q880", registry880))] == "Both state Wikidata item Q880."
    assert kalf.picture["record"] == "wikidata:Q880" and kalf.picture["via"]["card"] == "card:880"      # by the picture rule: one item, the artist agrees
    assert index.work_of("card:600").records == ("card:600",)               # two items state 2399, and err-card:9 is on another work
    boudin = index.work_of(BOUDIN)
    assert "err-card:9" in boudin.records and boudin is not index.work_of("card:600")
    # A record already on a work that only anchors a join keeps what it had: the Boudin item still lends the picture.
    assert entry in boudin.records and boudin.picture["record"] == "wikidata:Q17493818" and boudin.picture["via"] is None
    assert index.work_of("err-card:2") is None and index.work_of("err-card:3") is None and not {"err-card:2", "err-card:3"} & set(index.work_of(BCARD).records)
    # The work counts under each kind of record it now holds; a record on no work is still listed as its kind.
    finder = data["finder"]
    assert finder.bits[data["of_record"]["card:799"]] & finder.source_bits["err_card"]
    assert finder.bits[data["of_record"]["card:880"]] & finder.source_bits["wikidata_registry"]
    # The catalogue counts works, not records: of the five ERR cards two are on a work (one by its Munich number, one by its MNR number).
    sources = {x["kind"]: x for x in index.catalog()["sources"]}
    assert sources["err_card"]["records"] == 5 and sources["err_card"]["works"] == 2 and sources["err_card"]["work"] is True
