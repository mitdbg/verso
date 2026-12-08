# NARA collecting-point property cards

Source: US National Archives, record group 260 (Records of U.S. Occupation
Headquarters, World War II), the Ardelia Hall collection microfilms.
Federal records, public domain. Mosaic reads them directly from NARA.

| Series NAID | Microfilm | What |
|---|---|---|
| 3725277 | M1946 | Munich CCP property cards: accessions (Munich no. 1-50052) |
| 3725278 | M1946 | Munich CCP property cards: transfers |
| 3725279 | M1946 | Munich CCP property cards: Linz |
| 3725276 | M1946 | Munich CCP property cards: restitutions |
| 541599 | M1946 | Munich CCP photographs (series record only in the bulk export) |
| 2431627 | M1947 | Wiesbaden CCP property cards: accessions |
| 1560059, 1560060 | M1948 | Marburg CCP property cards |
| 1560057 | M1943 | ERR card file |

## Where the data comes from

- **Metadata**: NARA's public bulk export, S3 bucket
  `nara-national-archives-catalog`, `descriptions/record-groups/rg_260/*.jsonl`
  (snapshot 2026-04-09; no account). Not the Catalog API, whose terms forbid
  bulk download and caching.
- **Images**: the catalogue's public address
  `https://catalog.archives.gov/medialz/...`. The export names NARA's storage
  bucket (`s3.amazonaws.com/NARAprodstorage/lz/...`), which answers 403 to
  anonymous reads; `nara_catalog.public_image_url` rewrites the prefix
  (rule `nara-media-url-1`).
- Images stay out of git and out of the database. Records link to them.

## Modules

- `nara_catalog.py`: `harvest` streams the S3 export and keeps the target
  series (resumable, per-file SHA-256); one index row per card record (title split, Munich and
  depot numbers, NARA's "Associated name" kept verbatim and not treated as
  the artist, image URLs with roll and frame, NARA's own image text).
- `nara_images.py`: seeded, roll-stratified pilot sample; polite,
  resumable downloader: one request at a time, pause, User-Agent with a
  contact; stops on HTTP 403, on repeated 429 and under 200 GiB free disk;
  checks JPEG type and NARA's `objectFileSize`; layout
  `<series>/roll-<NNN>/` with one manifest per series; resumes from the
  manifests without re-hashing (`--verify` re-hashes).
- `nara_read.py`: Tesseract layout reader (printed labels as anchors), its
  fusion with NARA's own image text (`tesseract-nara-fusion-1`), and
  a vision-model reader that reserves each call's worst-case cost before
  calling (hard cap) and settles it with the reported cost.
- `nara_ccp.py`: read card to Mosaic records (property card, artwork,
  source documents, parties with roles, provenance events with interval
  dates). The owner box is split into owner, country, identification
  basis, custody and 1949 disposition stamps (stamps are never parties);
  Linz, K-, Hitler and ERR numbers come from the number line and
  Identifying Marks; auction sales and "Einbringer" consignors come from the
  back. Artwork keys: Munich number plus depot number, else the NARA id, and
  a key repeated within one series falls back to NARA ids (`artwork_keys`).
  Every normalised value keeps its original text and names its rule.
- `nara_pilot.py`: the command line (`harvest`, `index`, `collisions`,
  `sample`, `download`, `ocr`, `reread`, `llm`, `dhm`, `score`, `records`).
  The DHM probe waits 3 s between requests; dhm.de's robots.txt does not
  disallow the pages it reads.

The pilot report and the full-harvest plan are in
`pact/changes/mosaic-nara-cards/evidence/pilot-report.md`.
