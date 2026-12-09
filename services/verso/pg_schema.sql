-- Verso direct PostgreSQL serving schema (verso_serve) and writable app state (verso_app).
-- Designed for PostgreSQL 16/17 with pg_trgm for sub-50ms search, filtering,
-- dossiers, leads, movement networks, shortlists, and human OCR verification.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE SCHEMA IF NOT EXISTS verso_serve;
CREATE SCHEMA IF NOT EXISTS verso_app;

-- ---- verso_serve: read-only serving projection populated from Akmon / exports ----

CREATE TABLE IF NOT EXISTS verso_serve.meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verso_serve.records (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    kind_label TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    artist TEXT NOT NULL DEFAULT '',
    source JSONB NOT NULL,
    thumb JSONB,
    has_image BOOLEAN NOT NULL DEFAULT FALSE,
    picture_file TEXT NOT NULL DEFAULT '',
    body JSONB NOT NULL,
    search_vec TSVECTOR
);

CREATE TABLE IF NOT EXISTS verso_serve.numbers (
    record_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    norm TEXT NOT NULL,
    verbatim TEXT NOT NULL,
    how TEXT NOT NULL,
    sentence TEXT
);

CREATE TABLE IF NOT EXISTS verso_serve.confirmed (
    a TEXT NOT NULL,
    b TEXT NOT NULL,
    kind TEXT NOT NULL,
    label TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verso_serve.finding_records (
    finding TEXT NOT NULL,
    record_id TEXT NOT NULL,
    position INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS verso_serve.places (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    country TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    qid TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS verso_serve.stops (
    id BIGINT PRIMARY KEY,
    record_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    layer TEXT NOT NULL,
    status TEXT NOT NULL,
    place_id TEXT,
    written TEXT,
    words TEXT,
    field TEXT,
    how TEXT,
    reason TEXT,
    lang TEXT,
    y0 INTEGER,
    y1 INTEGER,
    date_words TEXT,
    date_how TEXT,
    stated_from INTEGER,
    stated_to INTEGER,
    country TEXT,
    together BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS verso_serve.joins (
    a TEXT NOT NULL,
    b TEXT NOT NULL,
    kind TEXT NOT NULL,
    why TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verso_serve.unresolved (
    written TEXT NOT NULL,
    layer TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    n INTEGER NOT NULL
);

-- Pre-joined works table: eliminates multi-minute in-memory WorkFinder boot scans!
CREATE TABLE IF NOT EXISTS verso_serve.works (
    id TEXT PRIMARY KEY,
    is_work BOOLEAN NOT NULL DEFAULT TRUE,
    title TEXT NOT NULL DEFAULT '',
    artist TEXT NOT NULL DEFAULT '',
    artist_note TEXT NOT NULL DEFAULT '',
    primary_kind TEXT NOT NULL DEFAULT '',
    kind_label TEXT NOT NULL DEFAULT '',
    record_ids TEXT[] NOT NULL,
    source_kinds TEXT[] NOT NULL,
    place_ids TEXT[] NOT NULL DEFAULT '{}',
    place_kinds TEXT[] NOT NULL DEFAULT '{}',
    primary_place_id TEXT NOT NULL DEFAULT '',
    primary_place_name TEXT NOT NULL DEFAULT '',
    held_now BOOLEAN NOT NULL DEFAULT FALSE,
    held_id TEXT NOT NULL DEFAULT '',
    held_name TEXT NOT NULL DEFAULT '',
    min_year INTEGER,
    max_year INTEGER,
    has_image BOOLEAN NOT NULL DEFAULT FALSE,
    picture_file TEXT NOT NULL DEFAULT '',
    has_differs BOOLEAN NOT NULL DEFAULT FALSE,
    differs_checks TEXT[] NOT NULL DEFAULT '{}',
    refs JSONB NOT NULL DEFAULT '[]'::jsonb,
    search_vec TSVECTOR
);

CREATE TABLE IF NOT EXISTS verso_serve.findings_meta (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS verso_serve.findings (
    id TEXT PRIMARY KEY,
    check_key TEXT NOT NULL,
    artifact TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    artist TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    body JSONB NOT NULL,
    search_vec TSVECTOR
);

CREATE TABLE IF NOT EXISTS verso_serve.translations (
    fr TEXT PRIMARY KEY,
    en TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verso_serve.config_cache (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL
);

-- ---- Source-attributed Actor / Human Trail & Event Claims (MOSAIC Workstream 1) ----

CREATE TABLE IF NOT EXISTS verso_serve.claim_evidence (
    id TEXT PRIMARY KEY,
    record_id TEXT NOT NULL,
    source_family TEXT NOT NULL,
    source_revision TEXT NOT NULL DEFAULT 'v1',
    locator TEXT NOT NULL,
    reader TEXT NOT NULL DEFAULT 'verso-extractor:v1',
    reading TEXT NOT NULL,
    reading_sha256 TEXT NOT NULL,
    graph_public BOOLEAN NOT NULL DEFAULT TRUE,
    public_excerpt TEXT,
    UNIQUE (record_id, source_revision, locator, reader, reading_sha256),
    CHECK (graph_public OR public_excerpt IS NULL)
);

CREATE TABLE IF NOT EXISTS verso_serve.actors (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    entity_kind TEXT NOT NULL DEFAULT 'unknown' CHECK (entity_kind IN ('person', 'organization', 'group', 'unknown'))
);

CREATE TABLE IF NOT EXISTS verso_serve.actor_kinds (
    actor_id TEXT NOT NULL REFERENCES verso_serve.actors(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('dealer', 'agency', 'collection', 'institution', 'gallery', 'auction_house', 'museum', 'aliu_listed')),
    evidence_id TEXT NOT NULL REFERENCES verso_serve.claim_evidence(id) ON DELETE CASCADE,
    PRIMARY KEY (actor_id, kind, evidence_id)
);

CREATE TABLE IF NOT EXISTS verso_serve.event_claims (
    id TEXT PRIMARY KEY,
    evidence_id TEXT NOT NULL REFERENCES verso_serve.claim_evidence(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN (
        'archival_mention', 'intake', 'transfer', 'purchase', 'seizure', 'consignment',
        'release', 'repatriation', 'restitution', 'reported_loss', 'decision', 'unknown'
    )),
    stance TEXT NOT NULL DEFAULT 'stated' CHECK (stance IN ('stated', 'qualified', 'denied', 'disputed')),
    duress TEXT NOT NULL DEFAULT 'unstated' CHECK (duress IN ('unstated', 'reported', 'qualified', 'denied', 'disputed')),
    attributed_to TEXT NOT NULL DEFAULT '',
    date_words TEXT,
    y0 INTEGER,
    y1 INTEGER,
    source_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS verso_serve.event_subjects (
    event_id TEXT NOT NULL REFERENCES verso_serve.event_claims(id) ON DELETE CASCADE,
    subject_key TEXT NOT NULL,
    evidence_id TEXT NOT NULL REFERENCES verso_serve.claim_evidence(id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    unit TEXT NOT NULL DEFAULT 'object' CHECK (unit IN ('object', 'lot', 'group', 'unknown')),
    quantity_min INTEGER CHECK (quantity_min IS NULL OR quantity_min >= 0),
    quantity_max INTEGER CHECK (quantity_max IS NULL OR quantity_max >= 0),
    PRIMARY KEY (event_id, subject_key),
    CHECK (quantity_min IS NULL OR quantity_max IS NULL OR quantity_min <= quantity_max)
);

CREATE TABLE IF NOT EXISTS verso_serve.event_parties (
    id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES verso_serve.event_claims(id) ON DELETE CASCADE,
    subject_key TEXT,
    actor_id TEXT REFERENCES verso_serve.actors(id) ON DELETE CASCADE,
    place_id TEXT,
    role TEXT NOT NULL CHECK (role IN (
        'reported_owner', 'presumed_owner', 'reported_injured_party', 'claimant',
        'seller', 'buyer', 'consignor', 'intermediary', 'custodian', 'sender', 'recipient',
        'origin', 'destination', 'site', 'issuing_body', 'collection', 'mentioned', 'unknown'
    )),
    written TEXT NOT NULL,
    stance TEXT NOT NULL DEFAULT 'stated' CHECK (stance IN ('stated', 'qualified', 'denied', 'disputed')),
    evidence_id TEXT NOT NULL REFERENCES verso_serve.claim_evidence(id) ON DELETE CASCADE,
    CHECK (actor_id IS NULL OR place_id IS NULL)
);

-- ---- Global Authority IDs (Getty ULAN/TGN/AAT & DNB GND) & Legal Corpus (MOSAIC Workstream 3) ----

CREATE TABLE IF NOT EXISTS verso_serve.authorities (
    scheme TEXT NOT NULL CHECK (scheme IN ('ulan', 'tgn', 'aat', 'gnd', 'wikidata', 'lexikon_at')),
    external_id TEXT NOT NULL,
    entity_class TEXT NOT NULL CHECK (entity_class IN ('person', 'organization', 'place', 'object_type', 'material', 'concept')),
    preferred_label TEXT NOT NULL,
    canonical_uri TEXT NOT NULL,
    release_id TEXT NOT NULL DEFAULT '',
    source_uri TEXT NOT NULL DEFAULT '',
    rights TEXT NOT NULL DEFAULT '',
    redirect_to TEXT,
    PRIMARY KEY (scheme, external_id)
);

CREATE TABLE IF NOT EXISTS verso_serve.authority_labels (
    scheme TEXT NOT NULL,
    external_id TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    label TEXT NOT NULL,
    normalized_label TEXT NOT NULL,
    label_kind TEXT NOT NULL DEFAULT 'preferred' CHECK (label_kind IN ('preferred', 'alt', 'historical')),
    PRIMARY KEY (scheme, external_id, language, normalized_label),
    FOREIGN KEY (scheme, external_id) REFERENCES verso_serve.authorities(scheme, external_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS verso_serve.authority_links (
    id TEXT PRIMARY KEY,
    scheme TEXT NOT NULL,
    external_id TEXT NOT NULL,
    actor_id TEXT REFERENCES verso_serve.actors(id) ON DELETE CASCADE,
    place_id TEXT,
    record_id TEXT,
    basis TEXT NOT NULL CHECK (basis IN ('source_stated', 'wikidata_crosswalk', 'curated_reference', 'reviewed_suggestion')),
    evidence_uri TEXT NOT NULL DEFAULT '',
    review_state TEXT NOT NULL DEFAULT 'verified' CHECK (review_state IN ('verified', 'suggested', 'rejected')),
    explanation TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (scheme, external_id) REFERENCES verso_serve.authorities(scheme, external_id) ON DELETE CASCADE,
    CHECK (num_nonnulls(actor_id, place_id, record_id) = 1)
);

CREATE TABLE IF NOT EXISTS verso_serve.legal_documents (
    id TEXT PRIMARY KEY,
    instrument_key TEXT NOT NULL,
    edition TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    title TEXT NOT NULL,
    issuer TEXT NOT NULL,
    jurisdiction TEXT NOT NULL,
    document_kind TEXT NOT NULL CHECK (document_kind IN ('international_principles', 'declaration', 'best_practices', 'commission_procedure', 'arbitration_framework')),
    legal_effect TEXT NOT NULL CHECK (legal_effect IN ('non_binding_principles', 'advisory_recommendation', 'binding_opinion_by_agreement', 'binding_arbitral_award')),
    published_on TEXT NOT NULL,
    effective_from TEXT,
    effective_to TEXT,
    source_uri TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    rights TEXT NOT NULL DEFAULT '',
    supersedes_id TEXT REFERENCES verso_serve.legal_documents(id),
    UNIQUE (instrument_key, edition, language)
);

CREATE TABLE IF NOT EXISTS verso_serve.legal_passages (
    document_id TEXT NOT NULL REFERENCES verso_serve.legal_documents(id) ON DELETE CASCADE,
    anchor TEXT NOT NULL,
    section_label TEXT NOT NULL,
    heading TEXT NOT NULL,
    text TEXT NOT NULL,
    search_vec TSVECTOR,
    PRIMARY KEY (document_id, anchor)
);

CREATE TABLE IF NOT EXISTS verso_serve.record_legal_links (
    record_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    anchor TEXT NOT NULL,
    relation TEXT NOT NULL CHECK (relation IN ('explicitly_cites', 'case_reference')),
    evidence_id TEXT NOT NULL,
    PRIMARY KEY (record_id, document_id, anchor, relation),
    FOREIGN KEY (document_id, anchor) REFERENCES verso_serve.legal_passages(document_id, anchor) ON DELETE CASCADE
);

-- ---- First-class Typed Cross-Source Record Links (auditable KB link graph) ----

CREATE TABLE IF NOT EXISTS verso_serve.record_links (
    id TEXT PRIMARY KEY,
    a TEXT NOT NULL,
    b TEXT NOT NULL,
    link_type TEXT NOT NULL CHECK (link_type IN (
        'same_wikidata_qid', 'same_mnr_number', 'same_munich_number',
        'same_linz_number', 'same_nk_number', 'same_err_number',
        'same_goering_number', 'ruling_cites_number', 'same_accession',
        'candidate_match', 'visual_candidate'
    )),
    identifier_kind TEXT NOT NULL,
    identifier_value TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('exact_authority', 'exact_wartime_number', 'cited_reference', 'candidate_review', 'visual_review')),
    disputed BOOLEAN NOT NULL DEFAULT FALSE,
    why TEXT NOT NULL,
    UNIQUE (a, b, link_type, identifier_value)
);

-- ---- verso_app: persistent writable researcher state (no flat JSONL files) ----

CREATE TABLE IF NOT EXISTS verso_app.shortlist (
    key TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    ids TEXT[] NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS verso_app.ocr_reviews (
    record_id TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('verified', 'corrected', 'flagged')),
    fields JSONB NOT NULL DEFAULT '{}'::jsonb,
    note TEXT NOT NULL DEFAULT '',
    adapter TEXT NOT NULL DEFAULT '',
    reviewer TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS verso_app.link_reviews (
    link_id TEXT PRIMARY KEY,
    decision TEXT NOT NULL CHECK (decision IN ('unreviewed', 'verified', 'rejected', 'disputed')),
    note TEXT NOT NULL DEFAULT '',
    reviewer TEXT NOT NULL DEFAULT '',
    akmon_synced BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---- Indexes (created idempotently; loader builds after bulk COPY for speed) ----

CREATE INDEX IF NOT EXISTS idx_vs_records_kind ON verso_serve.records (kind);
CREATE INDEX IF NOT EXISTS idx_vs_records_search ON verso_serve.records USING GIN (search_vec);
CREATE INDEX IF NOT EXISTS idx_vs_records_title_trgm ON verso_serve.records USING GIN (title gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_vs_records_artist_trgm ON verso_serve.records USING GIN (artist gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_vs_records_ocr ON verso_serve.records (id) WHERE (body->'fields' @> '[{"label": "OCR adapter"}]'::jsonb);

CREATE INDEX IF NOT EXISTS idx_vs_numbers_kind_norm ON verso_serve.numbers (kind, norm);
CREATE INDEX IF NOT EXISTS idx_vs_numbers_record ON verso_serve.numbers (record_id);

CREATE INDEX IF NOT EXISTS idx_vs_confirmed_a ON verso_serve.confirmed (a);
CREATE INDEX IF NOT EXISTS idx_vs_confirmed_b ON verso_serve.confirmed (b);

CREATE INDEX IF NOT EXISTS idx_vs_finding_records_finding ON verso_serve.finding_records (finding, position);
CREATE INDEX IF NOT EXISTS idx_vs_finding_records_record ON verso_serve.finding_records (record_id);

CREATE INDEX IF NOT EXISTS idx_vs_places_kind ON verso_serve.places (kind);
CREATE INDEX IF NOT EXISTS idx_vs_places_name_trgm ON verso_serve.places USING GIN (name gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_vs_stops_record_step ON verso_serve.stops (record_id, step);
CREATE INDEX IF NOT EXISTS idx_vs_stops_status_place ON verso_serve.stops (status, place_id) WHERE status = 'placed' AND place_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_vs_stops_years ON verso_serve.stops (y0, y1) WHERE status = 'placed';

CREATE INDEX IF NOT EXISTS idx_vs_joins_a ON verso_serve.joins (a);
CREATE INDEX IF NOT EXISTS idx_vs_joins_b ON verso_serve.joins (b);

CREATE INDEX IF NOT EXISTS idx_vs_works_title ON verso_serve.works (lower(left(title, 200)), id);
CREATE INDEX IF NOT EXISTS idx_vs_works_artist ON verso_serve.works (lower(left(artist, 200)), id);
CREATE INDEX IF NOT EXISTS idx_vs_works_place_name ON verso_serve.works (lower(left(primary_place_name, 200)), id);
CREATE INDEX IF NOT EXISTS idx_vs_works_is_work_title ON verso_serve.works (lower(left(title, 200)), id) WHERE is_work = TRUE;
CREATE INDEX IF NOT EXISTS idx_vs_works_featured ON verso_serve.works (
    (CASE WHEN has_image THEN 0 ELSE 1 END),
    (CASE WHEN array_length(source_kinds, 1) > 1 THEN 0 ELSE 1 END),
    (CASE WHEN has_differs THEN 0 ELSE 1 END),
    (CASE WHEN primary_kind IN ('notice', 'museum', 'card', 'err_card', 'dhm_linz', 'goering_record', 'ruling', 'diplomatie_209sup') THEN 0 ELSE 1 END),
    (CASE WHEN artist <> '' THEN 0 ELSE 1 END),
    lower(left(title, 120)),
    id
) WHERE is_work = TRUE;
CREATE INDEX IF NOT EXISTS idx_vs_works_held ON verso_serve.works (held_id) WHERE held_id <> '';
CREATE INDEX IF NOT EXISTS idx_vs_works_years ON verso_serve.works (min_year, max_year);
CREATE INDEX IF NOT EXISTS idx_vs_works_image ON verso_serve.works (has_image) WHERE has_image = TRUE;
CREATE INDEX IF NOT EXISTS idx_vs_works_differs ON verso_serve.works (has_differs) WHERE has_differs = TRUE;
CREATE INDEX IF NOT EXISTS idx_vs_works_sources ON verso_serve.works USING GIN (source_kinds);
CREATE INDEX IF NOT EXISTS idx_vs_works_record_ids ON verso_serve.works USING GIN (record_ids);
CREATE INDEX IF NOT EXISTS idx_vs_works_places ON verso_serve.works USING GIN (place_ids);
CREATE INDEX IF NOT EXISTS idx_vs_works_place_kinds ON verso_serve.works USING GIN (place_kinds);
CREATE INDEX IF NOT EXISTS idx_vs_works_differs_checks ON verso_serve.works USING GIN (differs_checks);
CREATE INDEX IF NOT EXISTS idx_vs_works_search ON verso_serve.works USING GIN (search_vec);
CREATE INDEX IF NOT EXISTS idx_vs_works_title_trgm ON verso_serve.works USING GIN (title gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_vs_findings_check ON verso_serve.findings (check_key);
CREATE INDEX IF NOT EXISTS idx_vs_findings_search ON verso_serve.findings USING GIN (search_vec);

CREATE INDEX IF NOT EXISTS idx_vs_evidence_record ON verso_serve.claim_evidence (record_id, source_family);
CREATE INDEX IF NOT EXISTS idx_vs_actors_label_trgm ON verso_serve.actors USING GIN (label gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_vs_events_evidence ON verso_serve.event_claims (evidence_id);
CREATE INDEX IF NOT EXISTS idx_vs_events_kind ON verso_serve.event_claims (kind);
CREATE INDEX IF NOT EXISTS idx_vs_parties_actor ON verso_serve.event_parties (actor_id, event_id);
CREATE INDEX IF NOT EXISTS idx_vs_parties_place ON verso_serve.event_parties (place_id, event_id);
CREATE INDEX IF NOT EXISTS idx_vs_parties_event ON verso_serve.event_parties (event_id, role);

CREATE INDEX IF NOT EXISTS idx_vs_auth_labels_norm ON verso_serve.authority_labels (scheme, normalized_label);
CREATE INDEX IF NOT EXISTS idx_vs_auth_links_actor ON verso_serve.authority_links (actor_id) WHERE actor_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_vs_auth_links_place ON verso_serve.authority_links (place_id) WHERE place_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_vs_auth_links_record ON verso_serve.authority_links (record_id) WHERE record_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_vs_legal_passages_search ON verso_serve.legal_passages USING GIN (search_vec);
CREATE INDEX IF NOT EXISTS idx_vs_record_legal_record ON verso_serve.record_legal_links (record_id);
CREATE INDEX IF NOT EXISTS idx_vs_record_links_a ON verso_serve.record_links (a);
CREATE INDEX IF NOT EXISTS idx_vs_record_links_b ON verso_serve.record_links (b);
CREATE INDEX IF NOT EXISTS idx_vs_record_links_type ON verso_serve.record_links (link_type);
