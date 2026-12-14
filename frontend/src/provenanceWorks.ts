/**
 * Art provenance's data: the calls and shapes of services/atlas/works.py and workfilter.py, computed from the export.
 * A mark is a work, not a record. A place is where a record puts a sale, an owner, a depot or a title holder, not always where the work was.
 */
import { fetchJson, type RecordField, type RecordImage, type RecordRow } from "./api";
import { markKit } from "./mapMarks";

export const KIND_WORDS: Record<string, string> = { depot: "Depot", collecting: "Collecting point", museum: "Museum", town: "Town", site: "Site" };
export const HOW_WORDS: Record<string, string> = { dated: "Dated by a record", museum: "A museum holds it", rule: "Depot from an undated card", undated: "No date on the record", overtaken: "Dated here, counted at another place or at none in those years" };
export const SOURCE_WORDS: Record<string, string> = { card: "National Archives card", museum: "Museum", notice: "French notice", wikidata: "Wikidata", ledger: "Dealer ledger", photo: "Photo" };
export const SOURCE_KINDS = Object.keys(SOURCE_WORDS);
/**
 * Art provenance draws every mark in one colour. A mark is works at a place, whatever kind of record names it: the kind
 * of record is a word beside a line and a filter, never a colour. The map's canvas needs a literal colour; the page's
 * own marks (the bars under the map) follow the theme through `--prov-mark`.
 */
export const MARK_COLOR = "#1d4f7c";
export const PATH_COLOR = "#15161a";
export const SOURCE_COLORS: Record<string, string> = Object.fromEntries(SOURCE_KINDS.map(k => [k, MARK_COLOR]));
/** The bars under the map are one kind too: works. */
export const STRIP_COLORS: Record<string, string> = { all: "var(--prov-mark)" };
export const oneKind = <T extends { bins: { total: number; counts: Record<string, number> }[] }>(timeline: T): T => ({ ...timeline, bins: timeline.bins.map(b => ({ ...b, counts: { all: b.total } })) });
export const SOURCE_SHORT: Record<string, string> = { card: "Cards", museum: "Museums", notice: "French notices", wikidata: "Wikidata", ledger: "Ledgers", photo: "Photos" };

export const PROV_MARKS = markKit({ families: SOURCE_KINDS, colors: SOURCE_COLORS, short: SOURCE_SHORT, noun: ["work", "works"], lineColor: PATH_COLOR, ownTotal: true, casing: "#ffffff",
  dominant: counts => SOURCE_KINDS.reduce((best, k) => (counts[k] || 0) > (counts[best] || 0) ? k : best, SOURCE_KINDS[0]) });

const countryNames = (() => { try { return new Intl.DisplayNames(["en"], { type: "region" }); } catch { return null; } })();
export const countryName = (code: string) => { if (!code) return ""; try { return countryNames?.of(code) ?? code; } catch { return code; } };

export interface MapPlaceInfo { id: string; name: string; lat: number; lon: number; kind: string; country: string }
export interface WorkPicture { file: string; record: string; title: string; artist: string | null; rights: string | null; source: string | null; label: string; caption: string; via?: { card: string; number: string; card_title: string; card_artist: string | null } }
export interface WorkSummary { id: string; title: string; artist: string | null; records: string[]; card_title: string | null; card_artist: string | null; picture: WorkPicture | null; places: number; first: number | null; last: number | null; now: string | null; through: string | null }
export interface FilterPlace extends MapPlaceInfo { works: number; sources: Record<string, number>; qid?: string | null; note?: string | null }
export interface FilterWork { /** Under a filter by place: the place that matched, the record that places the work there and its own words. */ placed?: { place_id: string; place: string; record: string; field: string; layer: string; words: string | null; date_words: string | null; undated: boolean; /** With years chosen: whether the step's years are the record's own or the year rule's ("by" a later date of the record, or the years its "place" worked), and the rule's years. */ years_from?: "record" | "rule"; rule?: "by" | "place" | null; rule_from?: number | null; rule_to?: number | null } | null; /** For a search by words: one record's own words around the match (matched words between \u0002 and \u0003), and what part of the record they are. */ matched?: { record: string; where: string; kind_label?: string; snippet: string } | null; /** For a search: the record states the number searched exactly; and, set by the list, the heading its part of the list opens with. */ exact?: boolean; heading?: string; /** Under a filter by difference: up to three checked differences, each in the finding's own sentence, and how many more. */ differs?: { check: string; text: string }[]; differs_more?: number; id: string; title: string; artist: string | null; /** The name the National Archives' catalogue files a card under, for a work known from a card alone: not always the artist. */ catalogue_name: string | null; picture: string | null; first: number | null; last: number | null; held_now: boolean; place: string | null; place_id: string | null; source: string[]; records: string[]; /** The numbers the entry's records state about the object, as written; the last may be "+N" more. */ refs?: { kind: string; label: string; value: string }[]; /** False for a record that belongs to no work (an auction lot, a sale): then its kind and the words for it. */ work?: boolean; kind?: string | null; kind_label?: string | null }
export interface FilterAnswer { now: number; first_year: number; located: number; no_place: number; /** With years chosen: works a record places at a matching place with no date, which no years can include. */ no_year: number; /** With years chosen and not in the result: works with a dated step at a matching place whose years the year rule counts at another place of the work, or at none. */ overtaken: number; /** Of works.total: the works, and the records that belong to no work. */ works_only: number; loose_records: number; /** Of loose_records: the records listed, by kind of record. */ records_by_kind?: Record<string, number>; places: FilterPlace[]; place_count: number; selected: { id: string; name: string } | null; facets: { how: Record<string, number>; source: Record<string, number>; kind: Record<string, number>; /** Per kind of difference, and "any": empty when the server has no checked differences. */ differs?: Record<string, number>; /** "yes": the entries with an image, were only those asked for. */ picture?: Record<string, number> }; /** The places a record says hold works now, with the works each holds under the filter, the held filter left out. */ holders: { id: string; name: string; works: number; /** The record's "now" line names a town, not a museum. */ town?: boolean }[]; /** The holder chosen, by name, and the works a record says it holds now with no other filter. */ held?: { id: string; name: string; works: number } | null; /** With years chosen: the works in the result that are in those years only by the year rule. */ by_rule?: number; /** With a search: the entries that state the number searched exactly (listed first). */ exact?: number; /** True when results came from typo-tolerant trigram matching. */ fuzzy?: boolean; works: { total: number; offset: number; limit: number; items: FilterWork[] } }
export interface PlaceCount extends MapPlaceInfo { n: number; included: string[]; drawn?: boolean; w?: number; far?: boolean }
export interface Opened { year: number; how?: "opened" | "founded" | "building"; source: string | null }
export interface WorksPlaceAnswer { place: MapPlaceInfo & { opened: Opened | null; qid?: string | null; note?: string | null }; note: string | null; year: number; /** Works a record places here, with or without a year; and works a record names here only on paper or in a list. */ named: number; named_only: number; before: { n: number; from: Record<string, number>; places: PlaceCount[] }; next: { n: number; places: PlaceCount[] } }
export interface PlaceMark { no: number; name: string; lat: number; lon: number; kind: string; id: string; dates: string; now: boolean }
export interface Route { from: [number, number]; to: [number, number]; solid: boolean }
/** The map's part of a work: one mark per place and the lines between them. The page's words are the records' own (WorkFile). */
export interface Story { marks: PlaceMark[]; routes: Route[]; today: string | null; artist: string; notice_url: string | null }
/** One statement of a record that names a place for a work (the export's stops), and a numbered step of the work's path. */
export interface StopRow { record_id: string; layer: string; status: string; place_id: string | null; written: string | null; words: string | null; field: string; how: string; lang: string | null; date_words: string | null; date_how: string | null }
export interface WorkStop { n: number | null; place: MapPlaceInfo | null; also: MapPlaceInfo[]; now: boolean; paper: string | null; rows: StopRow[] }
/** A checked finding that two of a work's records differ, in the finding's own sentence. */
export interface WorkDifference { id: string; check: string; name: string; summary: string }
export interface WorkAnswer { id: string; asked: string; /** False for a page of one record that belongs to no work (a sale, a lot); then its kind. A sale says how many lots the export holds for it. */ is_work?: boolean; kind?: string; kind_label?: string; lots?: { sale: string; count: number } | null; summary: WorkSummary | null; records: (RecordRow & { drawn: boolean })[]; joins: { a: string; b: string; kind: string; why: string }[]; picture: WorkPicture | null; notice: string | null; fields: { label: string; value: string }[]; material: string | null; size: string | null; mnr: string[]; munich: string[]; now: number; meta: { generation: string; exported_at: string }; story: Story; file: WorkFile; stops: WorkStop[]; differences: WorkDifference[] }
/** A work's research file (services/atlas/workfile.py): each record as itself, and how the records identify the object. */
export interface FileValue { parts: string[]; lang: string | null; from: string[] }
export interface FileNumber { kind: string; label: string; norm: string; value: string; stated: { record: string; from: string; verbatim: string; how: string; how_words: string; sentence: string | null }[] }
export interface FileOther extends RecordRow { label: string; shares: string[]; /** A card's catalogue name: the artist on some cards, the presumed owner on others. */ catalogued: string | null }
export type FileHistory = { kind: "notice"; paragraphs: { fr: string; en: { en?: string; fr?: string }[] }[]; translated: boolean }
  | { kind: "museum"; lines: string[]; lang: string | null; note_marks: number[] };
export interface FileFact { label: string; value: string; lang: string | null; /** The value is this other record's id (a lot's "Sale"): the fact opens it. */ record?: string }
export interface FileRecord { id: string; kind: string; kind_label: string; /** The export's note on this kind of record ("sale_note"). */ kind_note?: string | null; /** What the source says of its own record, where it says it. */ licence?: string | null; source_note?: string | null; credit?: string | null; label: string; title: string; artist: string | null; catalogued: string | null; ref: string | null; url: string | null; url_label: string | null; why: string[];
  facts: FileFact[]; blocks: FileFact[]; history: FileHistory | null; notes: { n: string; text: string }[]; images: RecordImage[]; image_note: string | null; reading: { image: number; text: string }[];
  cite: { title: string; artist: string | null; source: string | null; identifier: string; uri: string | null; text_of: string | null }; fields: RecordField[] }
export interface WorkFile { titles: { title: string; from: string[] }[]; identification: { key: string; label: string; values: FileValue[] }[];
  numbers: { stated: FileNumber[]; others: { total: number; items: FileOther[] } }; records: FileRecord[]; machine_reading: string }
export interface ViewBin { start: number; end: number; total: number; counts: Record<string, number> }
export interface ViewAnswer { timeline: { width: number; bins: ViewBin[]; dated: number; undated: number }; counts: Record<string, number>; works: number; places: number }
export interface SourceInfo { kind: string; label: string; /** Whether records of this kind can form a work; an auction sale or lot cannot. */ work?: boolean; records: number; works: number; works_placed: number; first: number | null; last: number | null; institutions: { name: string; records: number }[]; rights: { name: string; records: number }[]; link: string | null; /** The records' own licence and credit, and the export's note on the kind. */ licences?: { name: string; records: number }[]; credits?: { name: string; records: number }[]; note?: string | null }
export interface ProvConfig { generation: string; exported_at: string; now: number; first_year: number; works: number; located: number; no_place: number; /** Records of a kind that describes an object that no work joins: the Works list leaves them out. */ unjoined?: number; kinds: string[]; sources: SourceInfo[]; top_places: { id: string; name: string; works: number }[]; top_artists: string[]; top_people: string[] }
export interface PersonRow { name: string; records: number }
export interface LookupNumberHit { id: string; title: string; artist: string | null; kind_label: string; number_label: string; verbatim: string; picture: string | null }
export interface LookupActorHit { id: string; label: string; kind: string; claims: number }
export interface LookupAnswer {
  query?: string;
  numbers?: LookupNumberHit[];
  actors?: LookupActorHit[];
  places: { id: string; name: string; kind: string; country: string }[];
  people?: PersonRow[];
  works: FilterWork[];
}
export interface VisualSearchItem {
  rank: number;
  record_id: string;
  kind: string;
  kind_label?: string;
  title: string;
  artist: string;
  picture_file: string;
  image_url?: string;
  is_crop: boolean;
  geometric_verified: boolean;
  inliers: number | null;
  match_band: string;
  note: string;
}
export interface VisualSearchAnswer {
  total_indexed: number;
  elapsed_ms: number;
  encode_ms: number;
  items: VisualSearchItem[];
}
export interface VisualSearchStatus {
  available: boolean;
  reason: string | null;
  indexed_vectors: number | null;
  model: string | null;
  geometry_enabled: boolean;
}
export interface ProvRecord { id: string; kind: string; kind_label: string; title: string; artist: string | null; source: { name: string; ref: string; url: string | null; series?: string; licence?: string; note?: string; credit?: string }; fields: { label: string; value: string; lang?: string }[]; images: { url?: string; file?: string; rights?: string; source?: string; caption: string }[]; numbers: { kind: string; verbatim: string; how: string }[]; image_note: string | null; meta: { generation: string; kind_notes?: Record<string, string> } }
export interface LeadItem {
  id: string;
  title: string;
  artist: string;
  kind: string;
  kind_label: string;
  source_name: string;
  ref: string;
  cross_source: boolean;
  tier: "shared_identifier" | "artist_title" | "artist_title_size" | string;
  reasons: string[];
  status: string;
}
export interface LeadsAnswer {
  work_id: string;
  disclaimer: string;
  total: number;
  leads: LeadItem[];
}
export interface OcrReviewEntry {
  record_id: string;
  status: "verified" | "corrected" | "flagged";
  fields: Record<string, string>;
  note: string;
  adapter: string;
  reviewer: string;
  user_id?: string;
  updated_at: string;
}
export interface OcrReviewAnswer {
  enabled: boolean;
  review: OcrReviewEntry | null;
}
export interface OcrQueueItem {
  id: string;
  kind: string;
  kind_label: string;
  title: string;
  artist: string;
  source_name: string;
  ref: string;
  url: string;
  adapter: string;
  ocr_fields: Record<string, string>;
  images: { file?: string; url?: string; caption?: string; rights?: string }[];
  review: OcrReviewEntry | null;
}
export interface OcrQueueAnswer {
  enabled: boolean;
  total: number;
  offset: number;
  limit: number;
  summary: { total_ocr: number; unreviewed: number; verified: number; corrected: number; flagged: number };
  items: OcrQueueItem[];
}

export interface NetworkNode { id: string; name: string; kind: string; country: string; lat: number; lon: number; records: number; in_weight: number; out_weight: number }
export interface NetworkEdge { source: string; target: string; weight: number; sample_records: string[] }
export interface NetworkAnswer { nodes: NetworkNode[]; edges: NetworkEdge[]; summary: { nodes: number; edges: number; records: number } }

export interface ActorNetworkNode {
  id: string;
  label: string;
  entity_kind: string;
  kinds: string[];
  record_count: number;
  event_count: number;
  roles: string[];
  sources: string[];
}
export interface ActorNetworkEdge {
  source: string;
  target: string;
  relation: string;
  label: string;
  record_count: number;
  sample_records: string[];
}
export interface ActorEventClaim {
  event_id: string;
  record_id: string;
  record_title: string;
  source_family: string;
  kind: string;
  stance: string;
  duress: string;
  attributed_to: string;
  date_words: string | null;
  role: string;
  written: string;
  subject: string;
  unit: string;
  excerpt: string;
}
export interface ActorNetworkAnswer {
  actors: ActorNetworkNode[];
  edges: ActorNetworkEdge[];
  focus_actor: ActorNetworkNode | null;
  focus_events: ActorEventClaim[];
  summary: { actors: number; edges: number; records: number; events: number; disclaimer: string };
}

export interface LegalPassage {
  anchor: string;
  section_label: string;
  heading: string;
  text: string;
}
export interface LegalDocument {
  id: string;
  instrument_key: string;
  edition: string;
  language: string;
  title: string;
  issuer: string;
  jurisdiction: string;
  document_kind: string;
  legal_effect: string;
  legal_effect_label: string;
  published_on: string;
  effective_from: string | null;
  effective_to: string | null;
  source_uri: string;
  rights: string;
  supersedes_id: string | null;
  passages: LegalPassage[];
}
export interface FrameworksAnswer {
  total: number;
  documents: LegalDocument[];
  disclaimer: string;
}
export interface AuthorityItem {
  scheme: string;
  external_id: string;
  entity_class: string;
  preferred_label: string;
  canonical_uri: string;
  rights?: string;
  basis?: string;
  explanation?: string;
  link_count?: number;
}
export interface AuthoritiesAnswer {
  items: AuthorityItem[];
  total?: number;
  status?: string;
}
export interface ActorDossierAuthority {
  scheme: string;
  external_id: string;
  label: string;
  uri: string;
  basis: string;
  review_state: string;
  explanation: string;
}
export interface ActorDossierEvent {
  event_id: string;
  kind: string;
  stance: string;
  duress: string;
  attributed_to: string;
  date_words: string;
  y0: number | null;
  y1: number | null;
  role: string;
  written: string;
  record_id: string;
  source_family: string;
  record_title: string;
  record_artist: string;
  record_kind: string;
  record_kind_label: string;
  picture_file: string;
  excerpt: string;
}
export interface ActorDossierAnswer {
  actor: {
    id: string;
    label: string;
    entity_kind: string;
    kinds: string[];
    aliu_listed: boolean;
    aliu_notice: string | null;
    disclaimer: string;
  };
  authorities: ActorDossierAuthority[];
  variants: { id: string; label: string; entity_kind: string }[];
  stats: {
    claims: number;
    records: number;
    places: number;
    co_actors: number;
    first_year: number | null;
    last_year: number | null;
    by_event_kind: Record<string, number>;
    by_role: Record<string, number>;
    by_duress: Record<string, number>;
  };
  timeline: ActorDossierEvent[];
  co_actors: { id: string; label: string; entity_kind: string; shared_records: number }[];
  places: { id: string; name: string; kind: string; country: string; records: number }[];
  works: { id: string; title: string; artist: string; kind: string; kind_label: string; picture: string | null }[];
}

export interface KbStatsAnswer {
  akmon_store?: string | null;
  akmon_generation_id?: string | null;
  akmon_nodes?: number;
  akmon_edges?: number;
  visible_works: number;
  multi_record_works: number;
  cross_source_works: number;
  works_with_places: number;
  record_links_total: number;
  record_links_by_type: Record<string, number>;
  authorities_total: number;
  authorities_by_scheme: Record<string, number>;
  actors: number;
  event_claims: number;
}

/** What a filter asks of the service, as it travels. */
export interface WorksQuery { /** "1": only entries with an image. */ pic?: string; q: string; from: string; to: string; how: string; src: string; kind: string; place: string; differ?: string; /** One kind of difference (a check's key). */ differs?: string; /** A holder (a place id): only works a record says it holds now. */ held?: string; /** An auction sale (its record id, "sale:D-51"): only its lots. */ sale?: string; /** "1": only the records of a kind that describes an object that no work joins. */ loose?: string }
const qs = (o: Record<string, string | number | boolean | undefined>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) if (v !== "" && v !== undefined && v !== false) p.set(k, String(v));
  return p.toString();
};
/**
 * A list's own box ("find") narrows the same query as the page's words: the count above the filters, the map, the list, its
 * pager and its CSV all ask the service this one query, so they say one number.
 */
export const withFind = (f: WorksQuery, find: string): WorksQuery => find ? { ...f, q: [f.q, find].filter(Boolean).join(" ") } : f;
/** What a list's map frames: the query itself, or nothing for the unfiltered whole (the opening view already shows it). */
export const fitGoal = (f: WorksQuery): string => Object.values(f).some(Boolean) ? JSON.stringify([f.q, f.from, f.to, f.how, f.src, f.kind, f.place, f.held || "", f.differ || "", f.differs || "", f.sale || "", f.loose || ""]) : "";
/** The marks a list's map draws: with one named place chosen, that place alone (the answer also lists the works' other places). */
export const markedPlaces = <P extends { id: string }>(places: P[] | null, named: string): P[] | null => places && named ? places.filter(p => p.id === named) : places;
const filterQs = (f: WorksQuery) => qs({ q: f.q, y0: f.from, y1: f.to, how: f.how, src: f.src, kind: f.kind, place: f.place, held: f.held, differ: f.differ ? "true" : undefined, differs: f.differs, sale: f.sale, loose: f.loose ? "true" : undefined, pic: f.pic ? "true" : undefined });

/** The kinds of difference a check can find between two records, by the check's key, in the words the list uses. */
export const DIFFERS_LABELS: Record<string, string> = {
  "mnr-number-agrees": "On the Munich number", "number-artist": "On the artist", "number-object-kind": "On the kind of object",
  "number-size": "On the size", "ledger-dates": "On the dealer's dates", "ledger-price": "On the dealer's price",
};
/** The "Where two records differ" choice, as its select value: "" for any work, "any" for a difference of any kind, or a kind. */
export const differsChoice = (r: { differ: string; differs: string }): string => r.differs || (r.differ ? "any" : "");
/** The route keys a choice sets: "any" is the old link's differ=1; a kind is differs alone. */
export const differsKeys = (choice: string): { differ: string; differs: string } =>
  choice === "any" ? { differ: "1", differs: "" } : { differ: "", differs: choice };

export interface OntologyRecordSummary {
  id: string;
  kind: string;
  title: string;
  artist: string;
  source_name: string;
  ref: string;
  picture_file: string;
  picture_url: string;
}
export interface GraphContextAnswer {
  record_id: string;
  available: boolean;
  artists: { id: string; slug: string; name: string; qualifier: string; authorities: { scheme: string; external_id: string; uri: string }[] }[];
  holding_orgs: { id: string; slug: string; name: string; org_kind: string }[];
  collections: { id: string; slug: string; name: string; kind: string }[];
  sales: { id: string; slug: string; title: string; auction_house: string; date: string; city: string }[];
  archival_units: { id: string; slug: string; title: string; unit_kind: string }[];
  classifications: { id: string; code: string; label: string; uri: string }[];
  legal_frameworks: { id: string; doc_id: string; title: string; jurisdiction: string }[];
  exact_links: { record_id: string; title: string; artist: string; kind: string; source_name: string; edge_type: string; label: string; identifier_value: string }[];
  total_connections: number;
}
export interface CollectionListItem {
  id: string;
  slug: string;
  name: string;
  kind: string;
  err_code: string;
  record_count: number;
  owner: { id: string; type: "person" | "organization"; slug: string; name: string } | null;
}
export interface CollectionsListAnswer {
  total: number;
  all_total?: number;
  offset: number;
  limit: number;
  kinds: Record<string, number>;
  items: CollectionListItem[];
}
export interface CollectionDossierAnswer {
  collection: { id: string; slug: string; name: string; kind: string; err_code: string; note: string; disclaimer: string };
  owners: { id: string; type: "person" | "organization"; slug: string; name: string }[];
  stats: { records: number; by_kind: Record<string, number>; sample_capped: boolean };
  top_artists: { name: string; count: number }[];
  records: { total: number; offset: number; limit: number; items: OntologyRecordSummary[] };
}
export interface SaleListItem {
  id: string;
  slug: string;
  title: string;
  catalog_number: string;
  sale_code: string;
  sale_date: string;
  year: number | null;
  auction_house: string;
  city: string;
  country: string;
  source_name: string;
  lot_count: number;
}
export interface SalesListAnswer {
  total: number;
  all_total: number;
  nazi_era_total: number;
  offset: number;
  limit: number;
  top_cities: { name: string; count: number }[];
  top_houses: { name: string; count: number }[];
  items: SaleListItem[];
}
export interface SaleDossierAnswer {
  sale: {
    id: string;
    slug: string;
    title: string;
    catalog_number: string;
    sale_code: string;
    sale_date: string;
    year: number | null;
    auction_house: string;
    city: string;
    country: string;
    source_name: string;
    catalogue_record_id: string;
    disclaimer: string;
  };
  auction_house_org: { id: string; slug: string; name: string } | null;
  place: { id: string; name: string; country: string } | null;
  lots: { total: number; offset: number; limit: number; items: OntologyRecordSummary[] };
}
export interface EntityDossierAnswer {
  entity: {
    id: string;
    type: "person" | "organization";
    slug: string;
    name: string;
    org_kind: string;
    source_actor_id: string;
    disclaimer: string;
  };
  authorities: { id: string; scheme: string; external_id: string; label: string; uri: string }[];
  places: { id: string; name: string; country: string }[];
  associates: { id: string; type: "person" | "organization"; slug: string; name: string }[];
  collections: { id: string; slug: string; name: string; kind: string }[];
  sales: { id: string; slug: string; title: string; sale_date: string; city: string }[];
  archival_units: { id: string; slug: string; title: string; unit_kind: string }[];
  events: {
    total: number;
    items: { id: string; record_id: string; event_kind: string; role: string; date_words: string; duress: string; excerpt: string; source_family: string }[];
  };
  records: { role: "attributed" | "held"; total: number; offset: number; limit: number; items: OntologyRecordSummary[] };
}

export const works = {
  filter: (f: WorksQuery, opts: { sort: string; desc: boolean; offset: number; limit: number }, signal?: AbortSignal) => fetchJson<FilterAnswer>(`/api/atlas/provenance/works/filter?${filterQs(f)}&${qs(opts)}`, signal),
  view: (f: WorksQuery, box: number[] | null, signal?: AbortSignal) => fetchJson<ViewAnswer>(`/api/atlas/provenance/works/view?${filterQs(f)}${box ? `&box=${box.join(",")}` : ""}`, signal),
  place: (id: string, year: number, signal?: AbortSignal) => fetchJson<WorksPlaceAnswer>(`/api/atlas/provenance/works/place/${encodeURIComponent(id)}?year=${year}&offset=0&limit=1`, signal),
  work: (record: string, signal?: AbortSignal) => fetchJson<WorkAnswer>(`/api/atlas/provenance/works/work/${record.split("/").map(encodeURIComponent).join("/")}`, signal),
  record: (id: string, signal?: AbortSignal) => fetchJson<ProvRecord>(`/api/atlas/provenance/records/${id.split("/").map(encodeURIComponent).join("/")}`, signal),
  config: (signal?: AbortSignal) => fetchJson<ProvConfig>("/api/atlas/provenance/works/config", signal),
  people: (q: string, offset: number, signal?: AbortSignal) => fetchJson<{ total: number; items: PersonRow[] }>(`/api/atlas/provenance/works/people?${qs({ q, offset, limit: 25 })}`, signal),
  lookup: (q: string, signal?: AbortSignal) => fetchJson<LookupAnswer>(`/api/atlas/provenance/works/lookup?q=${encodeURIComponent(q)}`, signal),
  list: (q: string, person: string, offset: number, limit: number, signal?: AbortSignal) => fetchJson<{ total: number; items: unknown[] }>(`/api/atlas/provenance/works/list?${qs({ q, person, offset, limit })}`, signal),
  network: (opts: { y0?: number; y1?: number; layer?: string; kind?: string; focus?: string; limit?: number }, signal?: AbortSignal) =>
    fetchJson<NetworkAnswer>(`/api/atlas/provenance/network?${qs(opts)}`, signal),
  actorNetwork: (opts: { source?: string; role?: string; event_kind?: string; q?: string; focus?: string; limit?: number }, signal?: AbortSignal) =>
    fetchJson<ActorNetworkAnswer>(`/api/atlas/provenance/network/actors?${qs(opts)}`, signal),
  actor: (id: string, limit = 100, signal?: AbortSignal) =>
    fetchJson<ActorDossierAnswer>(`/api/atlas/provenance/actors/${id.split("/").map(encodeURIComponent).join("/")}?limit=${limit}`, signal),
  graphContext: (recordId: string, signal?: AbortSignal) =>
    fetchJson<GraphContextAnswer>(`/api/atlas/provenance/graph-context/${recordId.split("/").map(encodeURIComponent).join("/")}`, signal),
  collections: (opts: { q?: string; kind?: string; offset?: number; limit?: number } = {}, signal?: AbortSignal) =>
    fetchJson<CollectionsListAnswer>(`/api/atlas/provenance/collections?${qs(opts)}`, signal),
  collection: (slug: string, opts: { offset?: number; limit?: number } = {}, signal?: AbortSignal) =>
    fetchJson<CollectionDossierAnswer>(`/api/atlas/provenance/collections/${slug.split("/").map(encodeURIComponent).join("/")}?${qs(opts)}`, signal),
  sales: (opts: { q?: string; city?: string; year_from?: number; year_to?: number; nazi_era?: boolean; offset?: number; limit?: number } = {}, signal?: AbortSignal) =>
    fetchJson<SalesListAnswer>(`/api/atlas/provenance/sales?${qs(opts)}`, signal),
  sale: (slug: string, opts: { offset?: number; limit?: number } = {}, signal?: AbortSignal) =>
    fetchJson<SaleDossierAnswer>(`/api/atlas/provenance/sales/${slug.split("/").map(encodeURIComponent).join("/")}?${qs(opts)}`, signal),
  entity: (type: "person" | "organization", slug: string, opts: { offset?: number; limit?: number } = {}, signal?: AbortSignal) =>
    fetchJson<EntityDossierAnswer>(`/api/atlas/provenance/entities/${type}/${slug.split("/").map(encodeURIComponent).join("/")}?${qs(opts)}`, signal),
  visualSearchByRecord: (recordId: string, limit = 18, signal?: AbortSignal) =>
    fetchJson<VisualSearchAnswer>(`/api/atlas/provenance/visual-search/by-record/${recordId.split("/").map(encodeURIComponent).join("/")}?limit=${limit}&verify=true`, signal),
  frameworks: (opts: { q?: string; jurisdiction?: string } = {}, signal?: AbortSignal) =>
    fetchJson<FrameworksAnswer>(`/api/atlas/provenance/frameworks?${qs(opts)}`, signal),
  authorities: (opts: { q?: string; scheme?: string; entity_class?: string; place_id?: string; actor_id?: string; limit?: number } = {}, signal?: AbortSignal) =>
    fetchJson<AuthoritiesAnswer>(`/api/atlas/provenance/authorities?${qs(opts)}`, signal),
  kbStats: (signal?: AbortSignal) =>
    fetchJson<KbStatsAnswer>("/api/atlas/provenance/kb-stats", signal),
  visualSearchStatus: (signal?: AbortSignal) =>
    fetchJson<VisualSearchStatus>("/api/atlas/provenance/visual-search/status", signal),
  visualSearch: async (file: File, limit = 18): Promise<VisualSearchAnswer> => {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch(`/api/atlas/provenance/visual-search?limit=${limit}&verify=true`, {
      method: "POST",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      body: fd,
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const j = await res.json();
        if (j?.detail) detail = String(j.detail);
      } catch {
        // fallback to status
      }
      throw new Error(detail);
    }
    return res.json();
  },
  leads: (id: string, limit = 12, signal?: AbortSignal) =>
    fetchJson<LeadsAnswer>(`/api/atlas/provenance/works/work/${id.split("/").map(encodeURIComponent).join("/")}/leads?limit=${limit}`, signal),
  ocrReview: (recordId: string, signal?: AbortSignal) =>
    fetchJson<OcrReviewAnswer>(`/api/atlas/provenance/ocr-reviews?record_id=${encodeURIComponent(recordId)}`, signal),
  ocrQueue: (opts: { status?: string; q?: string; mine?: number; offset?: number; limit?: number }, signal?: AbortSignal) =>
    fetchJson<OcrQueueAnswer>(`/api/atlas/provenance/ocr-queue?${qs(opts)}`, signal),
  saveOcrReview: async (payload: { record_id: string; status: "verified" | "corrected" | "flagged"; fields: Record<string, string>; note?: string; adapter?: string }): Promise<OcrReviewEntry> => {
    const res = await fetch("/api/atlas/provenance/ocr-reviews", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const j = (await res.json()) as { detail?: string };
        if (j?.detail) detail = j.detail;
      } catch {
        const msg = await res.text().catch(() => "");
        if (msg) detail = msg;
      }
      throw new Error(detail);
    }
    const body = (await res.json()) as { review: OcrReviewEntry };
    return body.review;
  },
};
export const csvHref = (f: WorksQuery, table: "works" | "places", sort: string, desc: boolean) => `/api/atlas/provenance/works/filter.csv?${filterQs(f)}&${qs({ table, sort, desc })}`;
export const dossierHref = (id: string, format: "jsonld" | "markdown" = "jsonld") =>
  `/api/atlas/provenance/works/work/${id.split("/").map(encodeURIComponent).join("/")}/dossier?format=${format}`;
export const ocrExportHref = "/api/atlas/provenance/ocr-reviews/export.jsonl";

/** A record's work on the map: the record pages link here. */
export const workUrl = (record: string) => `/provenance/work/${record.split("/").map(encodeURIComponent).join("/")}`;
export const actorUrl = (id: string) => `/provenance/actor/${id.split("/").map(encodeURIComponent).join("/")}`;
export const fmt = (n: number) => n.toLocaleString("en-US");
export const worksWord = (n: number) => `${fmt(n)} ${n === 1 ? "work" : "works"}`;

/** The page of one record, as the address writes it: every part of the id encoded ("sale_lot:D-2005:0743[a]"). */
export const recordUrl = (id: string) => `/provenance/record/${id.split("/").map(encodeURIComponent).join("/")}`;

/**
 * The kinds of record the filter offers, as [kind, words], from the export (the config's sources): a kind the site was
 * not written for comes with the export's own words. Before the config is loaded, the six kinds the site knows.
 */
export const sourceOptions = (sources?: Pick<SourceInfo, "kind" | "label">[] | null): [string, string][] =>
  sources && sources.length ? sources.map(s => [s.kind, s.label || SOURCE_WORDS[s.kind] || s.kind]) : SOURCE_KINDS.map(k => [k, SOURCE_WORDS[k]]);
export const sourceWord = (kind: string, sources?: Pick<SourceInfo, "kind" | "label">[] | null) => sources?.find(s => s.kind === kind)?.label || SOURCE_WORDS[kind] || kind;
/** "auction lot" from the export's "Auction lot, 1930 to 1945": the words before the first comma, a capital kept where the next letter is one too ("ERR card"). */
export function kindNoun(label: string): string {
  const head = label.split(",")[0].trim();
  // A label that opens with a proper name keeps its capital.
  return /^[A-Z][a-z]/.test(head) && !/^(Wikidata|Goupil|Munich|French|National|Dutch|Russian|Getty)\b/.test(head) ? head[0].toLowerCase() + head.slice(1) : head;
}
/** A kind's noun in the plural: the word before any bracket takes the ending ("dealer stock book entries (Goupil)", "museum records (open data)"). */
export function kindPlural(noun: string): string {
  const m = /^(.*?)(\s*\(.*\))?$/.exec(noun) || [noun, noun, ""];
  const base = m[1], tail = m[2] || "";
  const many = /s$/.test(base) ? base : /[^aeiou]y$/.test(base) ? `${base.slice(0, -1)}ies` : `${base}s`;
  return `${many}${tail}`;
}
export const kindCount = (n: number, label: string) => { const noun = kindNoun(label); return `${fmt(n)} ${n === 1 ? noun : kindPlural(noun)}`; };
/**
 * The records listed that belong to no work, said by kind: "295,166 auction lots · 3,090 auction sales". A record of a
 * kind that can form a work (a card no other record joins) is still "a record not joined to a work".
 */
export function recordsLine(byKind: Record<string, number> | undefined, loose: number, sources?: Pick<SourceInfo, "kind" | "label" | "work">[] | null): string[] {
  if (!byKind) return loose ? [`${fmt(loose)} ${loose === 1 ? "record" : "records"} not joined to a work`] : [];
  let unjoined = 0;
  const parts: string[] = [];
  for (const [kind, n] of Object.entries(byKind)) {
    const s = sources?.find(x => x.kind === kind);
    const forms = s?.work ?? SOURCE_KINDS.includes(kind);
    if (forms) unjoined += n;
    else parts.push(kindCount(n, sourceWord(kind, sources)));
  }
  return [...parts, ...(unjoined ? [`${fmt(unjoined)} ${unjoined === 1 ? "record" : "records"} not joined to a work`] : [])];
}

/**
 * A search for a number lists first the entries that state it exactly, then those that hold its digits or words in a
 * text (services/atlas/workfilter.py `_ordered`). Each part opens with a heading, on every page it starts or continues on.
 */
export function groupHeadings<T extends { exact?: boolean }>(items: T[], exact: number, total: number): (T & { heading?: string })[] {
  if (!exact) return items;
  return items.map((it, i) => i > 0 && !!items[i - 1].exact === !!it.exact ? it
    : { ...it, heading: it.exact ? `States this number exactly (${fmt(exact)})` : `Contains these digits or words (${fmt(total - exact)})` });
}
/** An auction lot's number, from its id ("sale_lot:D-404:0288" -> "288", "sale_lot:D-51:0002[a]" -> "2[a]"); null for any other record. */
export function lotNumber(id: string): string | null {
  const parts = id.split(":");
  if (parts[0] !== "sale_lot" || parts.length < 3) return null;
  const last = parts.slice(2).join(":");
  return last.replace(/^0+(?=\d)/, "") || null;
}
/**
 * With years chosen, what puts a row's matched step in those years when it is the year rule, not a date of the record:
 * said with the record's own date words and the rule's years. Null where the record's own date does it.
 */
export function ruleYears(p: { record: string; place: string; date_words: string | null; rule?: "by" | "place" | null; rule_from?: number | null; rule_to?: number | null }): string | null {
  const thing = p.record.startsWith("card:") ? "card" : "record";
  if (p.rule === "by") {
    const date = (p.date_words || "").replace(/^by\s+/i, "");
    return `The ${thing} dates only its arrival at the collecting point${date ? ` (${date})` : ""}. It is counted at ${p.place} in these years by rule${p.rule_from != null ? `: at some time from ${p.rule_from} until then` : ""}.`;
  }
  if (p.rule === "place") return `No date on this ${thing}. Counted in these years because ${p.place} worked${p.rule_from != null && p.rule_to != null ? ` ${p.rule_from} to ${p.rule_to}` : " in them"}.`;
  return null;
}
/** A place page's Came from or Went to list: the first five places other than the page's own, or all of them once opened; `all` is how many there are when some are left out, else 0. */
export function nearPlaces<P extends { id: string }>(rows: P[] | undefined, own: string, opened: boolean, first = 5): { shown: P[]; all: number } {
  const others = (rows || []).filter(r => r.id !== own);
  return opened || others.length <= first ? { shown: others, all: 0 } : { shown: others.slice(0, first), all: others.length };
}
/** A holder as the Held now list offers it: its name, a town marked as such, and the works it would give. */
export const holderOption = (h: { name: string; works: number; town?: boolean }) => `${h.name}${h.town ? " (town named as the holder’s place)" : ""} · ${fmt(h.works)}`;
/** The count of a list in words that add up to its pager: "173,644 works and 3 auction lots". */
export function listCount(works: number, loose: string[]): string {
  if (!loose.length) return worksWord(works);
  return works ? `${worksWord(works)} and ${loose.join(" and ")}` : loose.join(" and ");
}

/** Every match's box, [west, south, east, north]; or, when they span more of the world than a map can show, the narrowest box holding 90% of the works on each axis. */
const WIDE_DEGREES = 60, SMALL_RESULT = 50;
function narrowest(places: FilterPlace[], value: (p: FilterPlace) => number, share: number): [number, number] {
  const sorted = [...places].sort((a, b) => value(a) - value(b));
  const need = sorted.reduce((n, p) => n + p.works, 0) * share;
  let best: [number, number] = [value(sorted[0]), value(sorted[sorted.length - 1])], held = 0, from = 0;
  for (let to = 0; to < sorted.length; to++) {
    held += sorted[to].works;
    while (held - sorted[from].works >= need) held -= sorted[from++].works;
    if (held >= need && value(sorted[to]) - value(sorted[from]) < best[1] - best[0]) best = [value(sorted[from]), value(sorted[to])];
  }
  return best;
}
export function fitBox(places: FilterPlace[]): [number, number, number, number] {
  const lons = places.map(p => p.lon), lats = places.map(p => p.lat);
  const full: [number, number, number, number] = [Math.min(...lons), Math.min(...lats), Math.max(...lons), Math.max(...lats)];
  if (full[2] - full[0] <= WIDE_DEGREES || places.length <= SMALL_RESULT) return full;
  const [w, e] = narrowest(places, p => p.lon, 0.9), [s, n] = narrowest(places, p => p.lat, 0.9);
  return [w, s, e, n];
}

/** "1925–1949", the span holding most of them: the bars left after setting aside the earliest and latest 3%. */
export function yearSpan(bins: ViewBin[]): string {
  const counts = bins.map(b => b.total), sum = counts.reduce((a, b) => a + b, 0);
  if (!sum) return "";
  let lo = 0, hi = counts.length - 1, acc = 0;
  while (lo < hi && acc + counts[lo] <= sum * 0.03) acc += counts[lo++];
  acc = 0;
  while (hi > lo && acc + counts[hi] <= sum * 0.03) acc += counts[hi--];
  return `${lo > 0 || hi < counts.length - 1 ? "mostly " : ""}${bins[lo].start}–${bins[hi].end}`;
}
