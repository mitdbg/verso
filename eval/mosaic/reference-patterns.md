# Mosaic reference patterns

These are the exact rules behind the reference counts in
`pact/changes/mosaic-deployment/designs/mosaic-deployment.md`, section 4.3.
The phase M1 evaluation uses only these rules. To change a rule, change this
file in a pull request and re-measure every count it affects. A different
pattern gives a different reference. For example, a looser R3 pattern tried
during review found 541 NGA records instead of 293.

## Inputs

| Name | File | Read as |
|---|---|---|
| Knoedler | `knoedler.csv` from the Getty Provenance Index CSV exports (S3) | `utf-8-sig` (the file starts with a byte-order mark) |
| Goupil | `goupil.csv` from the same exports | `utf-8-sig` |
| NGA | `data/objects.csv` from `NationalGalleryOfArt/opendata` | `utf-8`; raise the CSV field-size limit to at least 10^8 |

The counts were measured on 2026-10-13. M1 pins each file by date and SHA-256
in its snapshot manifest. The NGA file changed that day.

All regular expressions are Python `re`, case-insensitive (`re.I`). They are
applied to the NGA column `provenancetext`. On a Chicago record, the same
patterns are applied to `provenance_text`.

## Scope: the dealer-named pool

- A painting is one with `classification == "Painting"` (NGA). It may be of
  any date.
- A painting is **dealer-named** when `re.search(r"knoedler|goupil|boussod",
  provenancetext, re.I)` matches.
- NGA, 2026-10-13: 4,454 paintings, of which 487 are dealer-named.

## R1: the Getty editors' present location

- Take every Knoedler or Goupil row whose `Present Loc Inst` equals the
  museum's name exactly (NGA: `National Gallery of Art`).
- Join on `Present Loc Acc` = NGA `accessionnum`, both stripped of
  surrounding spaces.
- A pair is in scope when the joined object is a dealer-named painting.
- A pair is **museum as buyer** when `Buyer Name 1` or `Buy Auth Name 1`
  contains the museum's name (NGA: `national gallery`). These pairs are
  reported as their own group.

## R2: museum provenance that cites a Knoedler stock number

```
re.search(r"knoedler[^;]{0,120}(stock|no\.)", provenancetext, re.I)
```

NGA, 2026-10-13: 121 records, 100 of them paintings.

## R3: museum provenance that names Knoedler with a year

```
re.search(r"knoedler[^;]{0,200}\b1[89]\d\d\b", provenancetext, re.I)
```

The year must fall within the same provenance entry, meaning before the next
semicolon, and at most 200 characters after "Knoedler". NGA, 2026-10-13: 293
records, 207 of them paintings.

R3 and the dealer-named pool are selected from the museum's provenance text.
They are therefore valid only for the descriptions-only and verbatim-only
settings (design, section 4.3).

## R4: within the archives

Goupil rows that share a `goupil_object_ID` refer to the same object. That is
the source's own grouping.
