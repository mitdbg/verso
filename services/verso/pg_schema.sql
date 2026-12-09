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
