# Verso Roadmap (MOSAIC)

Prioritized next milestones following the initial public release of Verso:

## 1. High-value new data sources
- **DHM *Sonderauftrag Linz* (`linzdb`)** and **DHM Munich CCP (`dhm_ccp`)** structured metadata connectors (building on our NARA M1946 pilot)
- **Heidelberg University Library *German Sales*** (`germansales`) catalog metadata and remote IIIF/page pointers (pairing full digitized catalogs with Getty D-sales)
- **Austrian confiscation & restitution archives** (*Findbuch*, Mauerbach, Dorotheum 1938–1945) and **JDCRP** structured datasets
- **Legal reference documents** (Washington Principles, Terezin Declaration) and linking already-ingested restitution rulings (`uk_sap`, `at_beirat`, `nl_rc`, `de_bk`) directly to work files

## 2. Graph structure, entity linking & network analysis
- **Promote ERR Jeu de Paume cards (40,835 records)** from untyped document stubs to typed records with structured actor, collection, room, convoy, and depot edges
- **Probabilistic entity resolution + blind review UI** for artworks (across museums, auction lots, dealer stock books, and loss lists) and people/dealers/collectors (aligned to Getty ULAN, GND, and Wikidata)
- **Actor–depot–convoy network view** alongside the geographic map (supporting ERR/Jeu de Paume analysis and complementing *Networks of Impressionism*)
- **Transfer-type & duress modeling** (closing the `war-gap` blind spot for sales to Nazi agencies without encoding unattributed accusations)

## 3. Machine-assisted extraction & visual matching
- **Fine-tuned open-source VLM/HTR model** for NARA RG 260 and ERR property cards (combining Verso's NARA harvest + `nara_ccp.py` parser + 60-card gold set with partner hand-labeled cards and DHM transcripts)
- **Two-stage visual matching index** (detect/crop/deskew catalog plates & wall photos → dense embeddings such as DINOv2/SigLIP → learned geometric verification such as SuperPoint + LightGlue), storing vectors + remote archive URIs in the KG index

## 4. Continuous MOSAIC benchmark & access control
- **Tiered MOSAIC research benchmark** across extraction, entity/transfer linking, graph aggregation, and grounded multi-step synthesis (with explicit abstention scoring when sources are absent or reversed)
- **Read-policy enforcement on Provenance Ask** so partner-authenticated deployments can safely expose Ask over full held sources
