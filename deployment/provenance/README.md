# Provenance deployment

Checks wartime records of paintings against later records with Concord, at no model cost.
Design: `pact/archive/provenance-deployment/designs/provenance-deployment.md`, written when this
deployment lived in `mitdbg/okg`; it moved here under the change `provenance-deployment-move`.

It holds public records only, and no record or image is in this repository. Every finding is
a lead for a person to read. A finding does not show that a record is wrong or that a work
was looted.

## Run

This deployment has its own Python environment. `pyproject.toml` pins OKG to commit
`5ea4366ea42a` of branch `claude/concord-onto-dev` in `mitdbg/okg`, the only place Concord
exists. The root project stays on OKG v0.2.0-rc1, so run everything here from this folder and
never from the repository root. `mitdbg/okg` is private, so `uv sync` needs a GitHub login
that can read it.

```sh
cd deployment/provenance
uv sync --frozen                        # builds .venv here from uv.lock
export OKG_DSN=...                      # the deployment's own database
export OKG_DEPLOYMENTS_DIR=$(dirname "$PWD")   # Almagest's deployment/ folder
export PYTHONPATH=$PWD
export PROVENANCE_DATA_ROOT=...         # the folder of source files
export PROVENANCE_CREATOR_LABELS=...    # JSON: items (creator id -> labels), asked, failed_batches
export PROVENANCE_SIZE_UNITS=...        # JSON: items (item -> height and width, each [amount, unit]), asked, failed_batches
export PROVENANCE_SNAPSHOT=...          # A file the records source writes and the items source reads
uv run --frozen okg provision --deployment provenance --include records pack items owners museums --publish-once --source-workers 1 --json
uv run --frozen okg concord run --deployment provenance --to <generation> --verify --ensure-indexes --no-export --apply --json
# findings are in okg.concord_findings; `okg concord findings` reads the exported graph
```

To see the findings in Atlas, export them to a new folder. This reads the findings table in a
read-only session and the run's snapshot, and writes nothing to the database. Passes and
could-not-checks are kept as counts; only real findings keep their detail.

```sh
python export_findings.py --generation <generation> --code <commit> \
  --cards "$PROVENANCE_DATA_ROOT/laptop/sources-mosaic/nara/cards/cards.jsonl" --out <new folder>
```

It needs `psycopg` and no OKG. Atlas serves that folder when `ATLAS_FINDINGS_DIR` names it. The
folder holds public records and images, so it stays out of this repository. It keeps National
Archives images and images under a public-domain mark or CC0. CC BY images are kept when the Commons
records name who to credit: the image then carries that credit, its Commons page and its licence,
and Atlas shows them beside it. A CC BY image is not used as a thumbnail, which has no room for a
credit. CC BY-SA images and every other licence stay out, and so do the French notices' photos,
which are held only for comparison. No match score and no number a model read from a photo reaches
the file; the export refuses one that holds them.

After editing `source_registry.yaml` or `deployment.yaml`, claim the catalog again:
`uv run --frozen okg catalog ownership claim --deployment "$PWD" --force --json`.

The catalog's owner is tied to the deployment folder's path, so a database first claimed from
another folder, including the old `mitdbg/okg` folder, needs the same claim once.

`uv.lock` was generated from `uv.lock` at that OKG commit, so shared packages keep OKG's tested
versions. After changing the pin, seed it the same way before running `uv lock`.

After editing the pack's terms, regenerate `pack_modules/` with
`okg.substrate.concord.packs.generate_modules`; `test_pack.py` fails until you do.

## Test

```sh
cd deployment/provenance
uv sync --frozen --group dev
uv run --frozen pytest -q
```

The root test run does not collect these, and they cannot run in the root environment,
which has no Concord.

## Dealer names and the owner index

`reference/aliu_biographical_index.yaml` is a reviewed list drawn from the Art Looting Investigation
Unit's Final Report of 1 May 1946. `dealer-named` reads ownership text for its names. Being named is a
lead for a researcher, not evidence of wrongdoing or looting. A surname alone never counts. Of the
index's 1,102 entries the list keeps those the report describes as dealing or acting as an agent.
Entries that rest only on Schenker shipping papers, the Hotel Drouot and two very common names are
kept but give no result. People and firms the report records as persecuted are marked, and the
finding's detail says so. In Atlas each name appears on its record, with its sentence, under the
words that it is a lead; a persecuted person or firm is marked at the top of the record and first in
the list of names. The flag means the entry itself calls that person or firm Jewish, a refugee or
persecuted, or, for Goudstikker, says he was killed escaping Holland. Where the same entry speaks of
wartime dealing or says something the general mark would not fit, its `persecuted_note` gives it, and
Atlas shows that note with its source; 23 of the 32 flagged entries have one. The other marks say
that being named is a lead, not a finding about conduct. No mark says anyone took no part. The export
reads marks from this list, so a corrected entry shows at the next export.

Getty gives a few Knoedler and Goupil numbers to two different stock book entries, with other books,
artists and titles: K-1856, K-5714 and K-26044, and 12 in Goupil. Both entries are kept. Each goes
by the source file's key, such as `K-1856~3c2008ae`, the read counts them, and Atlas says the number
is shared. A museum citing such a number cannot say which entry it means, so it joins neither; none
does today.

The `owners` source lists every name it can read, with a normalised form and the record. It merges
nothing: possible variants are shown as candidates. Its names from free text are read by
capitalisation alone and are often wrong; each row says how it was read.

`uv run --frozen python -m provenance_sources.confiscation_list <snapshot> [out.tsv]` lists wartime
confiscations in museum ownership text, for reading. It is not a check and publishes nothing.

## Loss lists

These start from what was lost, not from an object. They are read with the other records, so they
need `records/rbs/text/*.txt` and `records/nk_wo2/oai_edm/page*.xml.gz` under the data root.

The Répertoire des biens spoliés (Etalab 2.0, from the ministry) gives one `loss_entry` per printed row,
from the saved text layer of 10 volumes. An entry is a claim by whoever reported the loss. It says
nothing about who owned the work, and a reporter is not an owner. Each entry keeps its volume, PDF page
and original lines, and says how it was read: see `provenance_sources/rbs_entries.py`.

- Three files are the ministry's annotated copies. They are read and marked `repeat_of`, and are not
  matched. The handwriting in them is not read. A fourth file, the painters' index, has no entries.
- The text layer drops ditto marks, so a blank artist column is carried down from the row above and
  marked `blank`. `artist_verbatim` is only what the row itself says.
- Some pages were read column by column. Their rows keep their number, file number and raw lines, and
  fill nothing else, because nothing there pairs a name with a title. They cannot be matched.

The Dutch WO2 portal gives one `portal_record` per record of its official bulk feed, each with
`portal_step` timeline rows that keep the archive reference. The portal states no terms on reuse, and
every record says so in `terms`. Thumbnail links and the portal's free-text research notes are left
out. A row that points to a restitution case keeps its name, date and link only. These records feed no
check yet.

`loss-list-match` compares each MNR notice and museum painting with the paintings and drawings on the
French list: see `provenance_sources/loss_match.py` for the rule. No model is asked. A possible match
is a lead for a person to read, and says nothing about ownership. No match does not clear a record.
NEPIP and the restitution-decision texts stay out until reuse is cleared.

The check is a draft and is off by default, because its precision is poor. The reader still makes its
rows. Turning it on needs an approval in the pack, and an entry and words in `export_findings.py`,
whose page refuses a check it has no words for. On a real read 169 of 95,222 records gave a possible match, and 2
of 30 read were likely the same work, as were 2 of the 9 MNR notices among those 30. Parsing is part of
the cause: 36 of 50 sampled painting rows were right. Before turning it on, read the rows' columns from
the word positions in the PDFs, and treat MNR notices apart from museums.

## Held text sources

`provenance_sources/document_sources.py` reads the text sources saved under `records/` into the
graph as documents, after every other reader: the UK Spoliation Advisory Panel reports (`uk_sap`),
the Dutch Restitutions Committee advice in Dutch and English (`nl_rc`), the Austrian advisory board
decisions (`at_beirat`), the German Advisory Commission recommendations (`de_bk`), the ALIU and
Bührle reports, the Russian lost-art catalogue pages and each object they list (`ru_lostart`), each
description unit of the Dutch archive inventory 2.08.42 (`na_snk`), each row of the NEPIP list,
the Open Art Data red-flag page and each name on it, and Getty's sale descriptions and catalogue
copies. A PDF is not read for text: the text was taken when it was fetched, and the PDF is hashed
only to find its address in the fetch log `logs/b3/<source>.jsonl`. Each document keeps its text
as written, its source's id and address, and the licence wording of its folder's `NOTE.md`. Some of
those notes forbid publishing (the Dutch committee, the German commission, NEPIP): these documents
are for the graph, and nothing exports them. A UK, Dutch, Austrian or German ruling keeps each NK,
Munich or inventory number it names as a `ruling_number` value, read by pattern with the words
around it. The value names are their own, so no check, the owner index or the pack reads them.
Every count is in `read_counts` under `doc_`.

## Limits

- Card text is the National Archives' machine reading. It has errors, so `number-artist`
  and `number-size` give leads, not facts.
- Card sizes are read only from the Measurements field, and only when no other unit is named.
  Wikidata sizes are converted by their stated unit; a size in an unknown unit is refused.
- Images are referenced by path and licence, and a path is given only for a file that exists.
- Whether an image file exists is read once per run, in the records source, and is not in its
  token. So a new image alone publishes nothing, and a deleted image stays published with its
  path until the source files change.
- `uv run --frozen python -m provenance_sources.wikidata_fetch labels|units` makes the two lookup files.
- French notices are read from saved pages (`records/pop_notices.jsonl.gz`, whose tail is cut off,
  and `records/pop_jdp.jsonl.gz`). A page that says it was not found is dropped and counted.
- A Munich number read from a notice is an extraction with its sentence, never a fact. Lines of
  "Autres numéros" that label a number as the Munich depot's are the best source. The free-text
  pattern also reads Linz, dealer, sale and catalogue numbers, and misses a number split from
  "Munich" by a semicolon. So `mnr-number-agrees` finds a disagreement only on a number tied to
  the depot, and anything else it cannot decide is a cannot tell.
- A photo link agrees with one blind model reader and no person checked it. It is not an automatic
  match, and every link carries that label. No check reads photo links.
- SMK (`records/smk_paintings.jsonl.gz`), the Rijksmuseum (`records/rijks_paintings.jsonl.gz`) and the
  Joconde table (`records/base-joconde.csv`, read as a stream) publish as `museum_painting` records,
  each with `ownership_event` steps. All three follow the existing rule: a painting with no making
  date, or one made after 1945, is left out and counted.
- Joconde keeps a row only when its Domaine list holds `peinture`, which is the museum's own class.
  Painted objects there include icons, wall paintings and a few palettes and fans. A making date
  read from a period is the period's last year: "4e quart 19e siècle" gives 1900.
- A size is the painting's without its frame: SMK's Netto, the Rijksmuseum's support, Joconde's size
  with no frame named. Joconde gives no unit in about half its rows, and those are read as
  centimetres and marked in `size_basis`. Two sizes that nothing tells apart stay blank, as do
  Joconde's numbered codes such as `H3`, a decimal broken by a space, and a side outside 1 to 1000 cm.
- An acquisition year is left blank for a span of years, a deposit dated after 1945, a loan, or a
  date that is only a lower limit. A Joconde deposit by 1945 keeps its year as an upper limit. SMK gives a span for about one work in six. The Rijksmuseum has no date field: the
  year comes from the last step of the history saying the museum received the work, so a work with
  no history has no year.
- SMK's notes hold a location history that says where a work hung, not who held it. It is left out.
  Joconde's ownership steps come from `Ancienne_appartenance`. `Historique` is mostly commentary, so
  it is kept in `provenance_verbatim` and gives no steps.
- A step's `party_name` on these three sources is the step's own text, not a parsed name. It marks
  that the step names a holder, so that `war-gap` does not call a holder's silence an open break.
- SMK steps are lines and sentences. A year in a step about an exhibition, deposit or book is not an
  ownership date, and two years in one Danish step are marked uncertain.
- `war-gap` reads English words. For Danish, Dutch and French steps the reader marks hedges as
  uncertain and marks a step that names a holder. `event_type` carries the rest, and no other check
  reads it: `holding` is a holder or a kept work in words the check cannot see, and `unread` means the
  words were not understood. An unread step is no firm date. A break beside one gets `unread`, so it
  could not be checked and is never a finding. Atlas does not show these two values. A Danish or
  Dutch step can stand beside a finding only when it is read as a sale that names no buyer.
- A named holder may have kept a work however long ago: a holder in 1803 and a museum in 1988 reads
  as could not check, not as a break.
- A seizure word counts only in a step's own words, not in a web address, or in a bracket or sentence
  that only cites a source. Seizure words are read in English and German, so a Danish, Dutch or French
  history of a seizure may not be reported as `seized`. The check also has no words for a forced sale
  to a Nazi agency, so a Rijksmuseum work sold to the Linz museum in 1942 passes as `spanned` when the
  dates connect. Read a `spanned` pass as "the dates connect", nothing more.
- An SMK attribution such as "Tilskrevet" is not in `artist_names`, which holds the museum's display
  name. A blank title falls back to the object id, because `title` is required.
- Run Concord with `--no-export` on this host. The first full export wrote 49,315 nodes and
  710,685 edges before it was stopped, and grew the database by about 0.18 GB per 1,000 rows.
  So `okg concord findings` shows nothing here; read `okg.concord_findings` instead.

## Places for the Atlas map

`export_places.py` adds `places.sqlite` to the folder after `export_records.py` has run. It reads
`records.sqlite` read-only, needs no database, no network and no model, and takes about half a minute:

```
python export_places.py --folder <the findings folder>
```

A row is a statement in a source, not a fact about ownership or about where a work was. Each keeps the
place as written, the source's words, how it was read, and its date as stated. A depot on a card has no
date of its own, so it reads "by" the card's arrival date, and the time control shows it from the depot's
first year, or 1939, up to that date. A collecting point's card with no date, or a notice sentence naming
a depot, counts as having no date, and shows only when a reader asks for those. Neither counts in the
histogram, which holds only dates a source states. Years are whole years, so 1945 takes in the collecting
points.

Coordinates come only from `reference/places.yaml`, a reviewed list drawn from Wikidata (CC0). Nothing is
guessed. A name off the list, a name two places share with nothing to tell them apart ("Frankfurt"), and
a name its qualifier contradicts ("Paris, Texas") stay unresolved and are counted; a country is too broad
to draw and is counted apart. The musée de Linz was planned and never built, so a sale to it is no stop at
Linz when its step speaks of a museum or Hitler's plan: "il se trouve à Linz" is the town. To add a place, add its Wikidata item and the spellings to the list and read the result.

Structured fields come first: a card's depot, the collecting point from its series, a museum, a notice's
location, a step's place. Reading comes second and is marked: a place in a museum step or a notice's
history, and a card's arrival and exit from the machine reading. On a real run, 233,617 statements were
placed at 630 places, 19,211 were left unresolved, mostly exits to a person or a depot off the list, and 2,159 named only a country. 98 sentences and steps about restitution decisions were left out.
The list's `measured` entries give each reading's accuracy, and the page shows them. They measure whether a
place shown is right, not how many a reader missed. Card exits were read against the machine reading,
not the card images.

Stops join into a route by rule. Two stops are joined by a line only when both are dated, in order and
under two years apart, with no step between them that lacks a place. A step naming only a country holds the
line only when the next stop lies in that country. Two towns one step names at once ("Paris and New York") are
not joined, and neither are two records dated to the same year, which say nothing of the order within it.
Everything else is a gap: `services/atlas/placemap.py`
decides this and the page has no other way to draw a line. Records are read together only on a stated link
with the work's own details agreeing: a Wikidata item stating both numbers, or a Munich number the notice ties
to the depot, each with the size agreeing, or the family name where a size is missing. Sizes that differ refuse.
A card two notices claim joins neither, and a join never runs on through a second notice. Of two cards with one number and subject,
one is drawn. So a route is the same from any record in it. A shared number alone
joins nothing: MNR 234 writes 1758, and card 1758 is another work. Photo links never join records. A sentence
or step about a restitution decision stays out of the file: its row stands so that no line crosses it, and the
page sends the reader to the record. Loss lists have no layer because no place
is read from them yet, and the Dutch portal, NEPIP and restitution decisions are not in the records file.

## Records for Atlas

`export_records.py` adds `records.sqlite` and open images to the folder `export_findings.py` made, so
Atlas can find, read and compare every record, not only findings:

```
OKG_DSN=... PROVENANCE_SNAPSHOT=... PROVENANCE_DATA_ROOT=... PYTHONPATH=<this folder> \
  python export_records.py --folder <the findings folder> --cards <cards.jsonl>
```

It reads the checks' rows in a read-only session and changes no database. It keeps eight kinds of
record, each number with how it was read, and refuses a match score, a model-read number, a
disallowed image and a photo link without its label. Card images stay at the National Archives.

After those eight it writes eleven more kinds, one record at a time so none is held whole
(`STREAMED_KINDS`): the held text sources from the snapshot, and the `museums` and `wikidata`
sources read again from the data root by their own readers. One table, `TERMS`, keyed on the
source, says how each may be shown: open (its own fields), reference only (title, identifying
numbers, maker and date fields, source and link; no text, description, provenance or owner, also not
in search), or withheld (nothing: the Dutch committee, the German commission, NEPIP, and any source
not in the table). None has an image or a map stop. The counts meta (`streamed`) lists per kind
what was written, how and under which licence words, every document and value left out with its
reason, and the readers' own counts.

Addresses and telephone numbers (d1417, d1418) are handled in two ways. A Goupil or Getty column
value that may hold one keeps its field, with the value replaced by "(withheld: this value may hold a
street address or telephone number)": a place column for any digit or street word, a name column for
a street or telephone word or a house number beside a place, a note column the same but the
house-number rule only beside a person's title (`GUARDS`). Inside a museum's own text, only a
numbered street address with a street word, or a telephone number after a telephone word, is replaced
in place by "[street address withheld]" or "[telephone number withheld]"; the rest of the text stays,
and the replacements are counted per museum. An address with no street word (a name then a number)
is not caught in museum text. Every street or telephone word in an open museum text, and in UK ruling
text, is listed with its context in `address-words-in-open-text.tsv` beside `records.sqlite`, with the
replaced spans masked. That file is for the operator to read; it is never deployed with
`records.sqlite`, because it quotes the addresses the export did not catch.

The two kinds `sale` and `sale_lot` are auction sales of 1930 to 1945 and their lots, from the "D" catalogues of the Getty Provenance Index, Sales Catalogs (Getty Research Institute, CC0; this project's selection and shape, so modified). Each `sale` gets one map stop at its city, on the layer `sale`; a lot has no stop. A sale record says only what the catalogue says. It does not show who owned a work, why it was sold, or whether a sale was forced. Getty entered lots for only some sales; a sale with none reads "No lots in the Getty data". Each lot shows its sellers and buyers as Getty wrote them, one field each, and they are searched. Street addresses and telephone numbers are removed from those two fields only, by `sale_records.without_address`; the graph keeps the original text. Titles and artists stay as the catalogue wrote them. A sale's own seller line and notes are not exported. A lot's first price is called a hammer price only where Getty's transaction is `Verkauft`; otherwise it is "Price as stated". `lot_date_modifier` is left out, because what its "+" means is unchecked. The sales file is read as `records` reads the rest; its `provenance_event` rows repeat the lots as auction offers and are left out and counted.

Rows of `dealer-named` are read here and not on the findings page, which would need a row per record.
A record that names someone shows who, in which sentence, and the report's section and pages. A
Knoedler entry no museum cites gets a record when it names someone. The export stops if a name has
no record to go on, is missing from the run's snapshot, or would read as an accusation: the report's
title for its index stays out of the citation.
