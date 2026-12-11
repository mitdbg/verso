/** Client for the read-only Atlas API. Every response names the pinned graph generation. */
import { remember, setTag, tagged } from "./apiCache";
import { takePage } from "./prefetch";

export type FamilyId = "papyri" | "inscriptions" | "objects" | "finds" | "specimens" | "samples" | "texts" | "hoards" | "coins" | "other";
/** Coin finds: listed under Objects and on a place, and drawn as their own map layer at the finds' own coordinates. */
export const COIN_FAMILIES: FamilyId[] = ["hoards", "coins"];
/**
 * Families that put a place on the map, in display order. A coin hoard is evidence at its find
 * place like any other record; a single coin is not (it is listed, and drawn as a layer).
 */
export const MAP_FAMILIES: FamilyId[] = ["papyri", "inscriptions", "objects", "finds", "specimens", "samples", "hoards", "texts"];
/** Families of records (texts are works reached through papyri). */
export const RECORD_FAMILIES: FamilyId[] = ["papyri", "inscriptions", "objects", "finds", "specimens", "samples", "hoards"];
export interface Family { id: FamilyId; label: string; one: string; many: string; subtypes: string[]; on_map: boolean }
export interface Dataset {
  id: string; title: string | null; publisher: string | null; licence: string | null;
  homepage: string | null; export_policy: string | null; record_count: number | null;
  /** "CC BY 4.0" and its deed, cut from the licence sentence by the service. */
  licence_name?: string | null; licence_url?: string | null;
}
export interface Period { id: string; label: string; short: string; start: number | null; end: number | null; region?: string | null; count: number;
  /** Regional periods counted with this one, and ones that overlap it without being counted. */
  includes?: string[]; partial?: string[] }
export interface Totals {
  families: Record<FamilyId, number>;
  by_dataset: Partial<Record<FamilyId, Record<string, number>>>;
  attributed: number; attributed_by_dataset: Record<string, number>;
}
export interface AtlasConfig {
  generation: string; deployment: string; families: Family[]; datasets: Dataset[];
  subtypes: { subtype: string; count: number }[];
  periods: Period[]; totals: Totals; top_works: WorkRow[];
  timeline_axis?: { start: number; end: number; width: number };
  /** The service holds the provenance findings folder (services/atlas/findings.py). */
  provenance_findings?: boolean;
  /** The findings folder holds the records file (services/atlas/workbench.py). */
  provenance_records?: boolean;
}
export interface PlaceNames { name: string; uncertain: boolean; alt: { name: string; uncertain: boolean }[]; qualifier: string | null }
export interface MapPlace {
  id: string; name: string; lat: number; lon: number; precise: boolean; uncertain: boolean;
  counts: Record<FamilyId, number>; total: number; attributed: number; sources: number; parent: string | null;
}
export interface MapPage { generation: string; places: MapPlace[]; count: number; total: number; withEvidence: number }
export interface FilterTotals {
  generation: string; totals: Totals; period_counts: Record<string, number>;
  texts: { works: WorkRow[]; authors: { id: string; name: string; papyri: number }[]; work_total: number; author_total: number };
  timeline: Timeline;
}
export interface SearchHit {
  id: string; subtype: string; family: FamilyId | null; label: string; title: string; subtitle: string | null; exact: boolean;
  summary: string | null; excerpt: string | null; text_withheld: boolean;
  lat: number | null; lon: number | null; start_year: number | null; end_year: number | null;
  place?: { id: string; title: string; lat: number; lon: number } | null; periods?: string[];
}
export interface SearchPage {
  generation: string; query: string; subtype: string | null; offset: number; limit: number; next_offset: number | null;
  total: number | null; total_basis: string | null; results: SearchHit[];
}
export interface SearchCounts { generation: string; query: string; window: number; capped: boolean; types: { subtype: string; count: number; basis: string | null }[] }
export interface WorkRow {
  id: string; title: string; author_id: string | null; author: string | null;
  counts: Partial<Record<"papyri" | "lexicon" | "treebank" | "editions", number>>; papyri_here?: number;
}
export interface Lookup {
  generation: string; query: string;
  places: { id: string; title: string; names?: PlaceNames; records: number; lat: number; lon: number }[];
  works: WorkRow[]; authors: { id: string; name: string; evidence: number }[]; periods: Period[];
  people?: PersonRow[];
}
/** A person, community or institution in a list. */
export interface PersonRow {
  id: string; subtype: string; name: string; kind: string | null; group: string; description: string | null;
  start_year: number | null; end_year: number | null; attested: boolean; mentions: number; places: number; author: boolean;
  /** At one place: how the place is tied to them ("born here"). */
  how?: string | null; source?: string | null;
}
export interface PeoplePage { group: string; total: number; offset: number; limit: number; groups: { key: string; label: string; count: number }[]; items: PersonRow[];
  /** Under a year filter: how many records of the group carry no years and are therefore left out; `all`: every record the graph holds. */
  undated?: number; all?: number }
/** One entry of a museum object's ownership history, as the museum's record gives it. */
export interface ProvenanceEvent {
  id: string; sequence: number; type: string; direction: string; party: string | null; role: string | null; anonymous: boolean;
  date_text: string | null; start_year: number | null; end_year: number | null; place: string | null; uncertain: boolean;
  entry: string | null; notes: string[]; footnotes: string[]; citations: string[]; basis: string | null;
  actors: { id: string; label: string; subtype: string | null }[];
}
export interface ProvenanceGap { from: number; to: number; years: number; after?: number; to_acquisition?: boolean; undated_between?: number }
export interface Provenance {
  documented: "true" | "false" | "unknown"; documented_label: string; documented_meaning: string; earliest_year: number | null;
  events: ProvenanceEvent[]; gaps: ProvenanceGap[]; unplaced_gaps: ProvenanceGap[];
  no_provenance: boolean; no_find_record: boolean; find_uncertain: boolean; undated_entries: number;
  acquisition: { method: string | null; year: number | null; year_basis: string | null; party: string | null; fund: string | null };
  accession_number: string | null; credit_line: string | null; findspot: string | null; findspot_basis: string | null;
  text: string | null; nazi_era_flag: boolean; museum: string | null; url: string | null; museum_dataset: string | null;
}
export interface MuseumSummary {
  dataset: string; objects: number;
  placed: { findspot: number; culture: number; none: number };
  documented: { true: number; false: number; unknown: number };
  acquisition: FacetValue[]; acquired: Timeline;
  kinds: Record<string, number>; top: Record<string, FacetValue[]>;
  periods: (Period & { count: number })[];
  places: { id: string; title: string; lat: number; lon: number; objects: number }[];
}
export interface CoinTerm { id: string; label: string; subtype: string; stated: boolean; coins: number; lat: number | null; lon: number | null }
export interface HoardInfo {
  mints: CoinTerm[]; authorities: CoinTerm[]; uncertain_mints: string[];
  closing_date: string | null; closing_start: number | null; closing_end: number | null; discovery_year: number | null;
  findspot: string | null; inventory: string | null; type_count: number | null;
}
export interface ActorInfo {
  group: string | null; kind: string | null; names: string[]; date_text: string | null; date_basis: string | null;
  identifiers: { scheme: string; label: string; value: string; url: string | null }[];
  attested: boolean; name_type: string | null; documents: { id: string; title: string }[]; mentions: number;
  roles: string[]; occupations: string[]; affiliations: string[];
  places: { id: string; title: string; lat: number | null; lon: number | null; roles: string[]; how: string | null; has_page: boolean }[];
  same: PersonRow[];
  authors: { id: string; name: string; work_total: number; works: WorkRow[]; papyri: number }[];
}
export interface ValuePage { family: FamilyId; kind: string; total: number; offset: number; limit: number; items: FacetValue[] }
export interface FindPoints { family: FamilyId; rows: [string, number, number, string, number | null, number | null, number][]; total: number; unplaced: number }
export interface LinkItem {
  id: string; label: string; subtitle?: string | null; lat: number | null; lon: number | null;
  start_year?: number | null; end_year?: number | null; distance_km: number | null; overlap_fraction: number | null;
  measure?: string | null; basis?: "culture";
}
export interface LinkGroup { edge_type: string; direction: "out" | "in"; subtype: string; total: number; items: LinkItem[] }
export interface Rights {
  record_licence: string | null; record_licence_uri: string | null; licence_restriction: string | null;
  dataset_licence: string | null; export_policy: string | null; export_allowed: boolean; text_withheld: boolean;
}
export interface Citation {
  text: string; title: string; identifier: string; uri: string | null; source: string | null; publisher: string | null;
  licence: string | null; graph: string; version_date: string | null; version_id: string;
}
export interface AtlasRecord {
  id: string; subtype: string; label: string; family: FamilyId | null; uri: string | null;
  display?: { title: string; subtitle: string | null; descriptive: boolean; names?: PlaceNames };
  summary?: string | null;
  lat: number | null; lon: number | null;
  attributes: Record<string, unknown>;
  body: { field: string; text: string }[];
  withheld: { text_withheld: boolean; fields: string[] };
  dataset: Dataset | null; rights: Rights; citation: string; cite?: Citation; links: LinkGroup[];
  /** Read with the record, by type: a museum object's chain, a museum's holdings, a hoard's contents, a mint's finds, a person. */
  provenance?: Provenance; museum?: MuseumSummary; hoard?: HoardInfo; mint_finds?: MintFinds | null; actor?: ActorInfo;
  /** An isotope specimen's measurement records, each with its attributes (isotope values, sample, yield). */
  measurements?: ({ id: string } & Record<string, unknown>)[];
  /** An isotope measurement's specimen is a person's remains. */
  specimen_human?: boolean;
  /** Records the matcher suggests may describe the same object (a suggestion, never a decision). */
  same_object?: SameObjectSection;
}

/* ---------- records that may be the same object (services/atlas/matching.py) ---------- */

export type Band = "likely" | "unclear" | "unlikely";
export interface Evidence { field: string; left: unknown; right: unknown; result: string; weight: number | null; note: string }
export interface MatchRecord {
  id: string; label: string; subtitle: string | null; subtype: string | null; family: FamilyId | null;
  dataset: { id: string; title: string | null } | null; start_year: number | null; end_year: number | null;
}
export interface Candidate extends MatchRecord {
  score: number | null; band: string | null; setting: string | null; matcher_version: string | null;
  keys: string[]; contradictions: number; reason: string; evidence: Evidence[];
  /** This record's search found more candidates than the cap and kept the best. */
  capped: boolean; rank: number | null;
  /** The pair is in a blind labelling sample: its score and band are held back. */
  held_back?: boolean;
}
export interface SameObjectSection { available: boolean; total: number; cap: number; capped: boolean; items: Candidate[] }
export interface MatchLink {
  score: number | null; band: string | null; setting: string | null; matcher_version: string | null; keys: string[];
  evidence: Evidence[]; contradictions: number; reason: string; source: string;
  rank_from_source: number | null; rank_from_target: number | null; source_capped: boolean; target_capped: boolean;
}
export interface AlignedRow {
  field: string; label: string; left: string | null; right: string | null; left_cut: boolean; right_cut: boolean;
  long: boolean; evidence: Evidence[]; from_evidence?: boolean;
}
export interface Verdict {
  id: string; outcome: string | null; reasons: string | null; fields_relied_on: string[]; asserted_by_kind: string | null;
  model: string | null; model_version: string | null; matcher_version: string | null; setting: string | null;
  confidence: number | null; asserted_at: string | null;
}
export type PairRecord = Pick<AtlasRecord, "id" | "subtype" | "family" | "label" | "display" | "summary" | "uri" | "dataset" | "rights" | "withheld"> & {
  /** Mapped places the record names or lies near, for the map. */
  places: { id: string; label: string | null; lat: number; lon: number }[];
};
export interface PairView {
  left: PairRecord; right: PairRecord; link: MatchLink | null; rows: AlignedRow[];
  verdict: { latest: Verdict | null; count: number; held_back?: boolean }; decisions: { available: boolean; note: string };
  /** The pair is in a blind labelling sample: score, band and the model's opinion are held back. */
  held_back?: boolean;
}
export interface QueueItem { a: MatchRecord; b: MatchRecord; score: number | null; band: string | null; setting: string | null; keys: string[]; contradictions: number; reason: string; held_back?: boolean }
export interface QueuePage {
  band: string; sources: string; offset: number; limit: number; total: number; all: number; items: QueueItem[];
  bands: { band: string; count: number }[];
  source_pairs: { key: string; count: number; datasets: { id: string; title: string | null }[] }[];
  decisions: boolean;
}
/** One record as the blind labelling page shows it: the matcher's view, nothing that gives the answer. */
export interface LabelView {
  material: string | null; date_text: string | null; date_range: [number | null, number | null] | null;
  place_text: string | null; place_uri: string | null; place_name: string | null; size: string | null; description: string | null;
  translation: string | null; text_body: string | null; publication: string | null; title: string | null;
}
export interface LabelNext {
  labeller: string; token: string; done: number; total: number;
  /** Whether an earlier answer can be undone. */
  undo: boolean;
  item: { key: string; left: LabelView; right: LabelView } | null;
}
export type LabelValue = "same" | "not_same" | "unsure";
export interface LabelSaved { saved: boolean; already: boolean; label: LabelValue | null; done: number; total: number }

/** The labelling page's requests: never kept, by the browser or by this page. */
async function labelRequest<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, { cache: "no-store", ...init, headers: { Accept: "application/json", ...(init?.headers || {}) } });
  } catch {
    throw new AtlasApiError("The Atlas service could not be reached.", 0);
  }
  if (!response.ok) {
    let detail = `The Atlas service answered ${response.status}.`;
    try { const body = await response.json() as { detail?: unknown }; if (typeof body.detail === "string") detail = body.detail; } catch { /* keep the status */ }
    throw new AtlasApiError(detail, response.status);
  }
  return await response.json() as T;
}
export const labelling = {
  next: () => labelRequest<LabelNext>("/api/atlas/labelling/next"),
  undo: (token: string) => labelRequest<{ undone: boolean; done: number; total: number }>("/api/atlas/labelling/undo", {
    method: "POST", body: "{}", headers: { "Content-Type": "application/json", "X-Atlas-Label-Token": token },
  }),
  answer: (token: string, body: { key: string; label: LabelValue; note: string }) =>
    labelRequest<LabelSaved>("/api/atlas/labelling/labels", {
      method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json", "X-Atlas-Label-Token": token },
    }),
};

export interface TimelineBin { start: number; end: number; counts: Partial<Record<FamilyId, number>>; total: number;
  /** In-view timelines: records with broad dates, spread over their centuries (1/width each). */
  spread?: number; spread_counts?: Partial<Record<FamilyId, number>> }
export interface Timeline { width: number | null; start?: number; end?: number; rule?: string; bins: TimelineBin[]; undated: number; dated: number; unmapped_dated?: number }
export interface ViewPeriod { id: string; short: string; label: string; start: number; end: number; region?: string | null; count: number }
export interface ViewSummary {
  generation: string;
  timeline: Timeline & { broad: number; broad_years: number };
  counts: Partial<Record<FamilyId, number>>; places: number; periods: ViewPeriod[];
}
export interface PlaceRef { id: string; title: string; records: number }
export interface PlaceSummary {
  generation: string;
  place: { id: string; title: string; pleiades_title: string; names: PlaceNames; lat: number; lon: number; precision: string | null };
  total: number;
  mints: { id: string; label: string; nomisma_id: string; uri: string; basis: string[]; distance_km: number | null }[];
  parent: PlaceRef | null; sub_sites: PlaceRef[];
  counts: Record<FamilyId, number>; all_counts: Record<FamilyId, number>;
  attributed: number; all_attributed: number;
  basis: { refers_to_place: number; near_place: number; culture: number; nearest_km: number | null; farthest_km: number | null };
  sources: { id: string; count: number }[];
  /** The first page of the record list the place page opens on. */
  first_page?: { family: string; q: string; sort: string; total: number; offset: number; limit: number; kind: "records" | "works"; items: (PlaceRecord | WorkRow)[] } | null;
  timeline: Timeline;
  periods: (Period & { count: number })[];
  texts: { total: number; works: WorkRow[]; authors: { id: string | null; name: string; papyri_here: number; works: number }[] };
  /** People, communities and institutions tied to the place (they are not counted as records). */
  people?: number;
}
export interface PlaceRecord {
  id: string; subtype: string; family: FamilyId; title: string; subtitle: string | null;
  start_year: number | null; end_year: number | null;
  basis: ("refers_to_place" | "near_place" | "culture")[]; distance_km: number | null; text_withheld: boolean; periods: string[];
  origin?: string | null;
}
export type PlaceRecordsPage = { generation: string; place: string; family: string; offset: number; limit: number; total: number }
  & ({ kind: "records"; items: PlaceRecord[] } | { kind: "works"; items: WorkRow[] });
export interface WorkPlace { id: string; title: string; lat: number; lon: number; precision: string | null; papyri: number; parent?: string | null }
export interface Papyrus {
  id: string; title: string; subtitle: string | null; start_year: number | null; end_year: number | null;
  origin: string | null; located?: boolean; periods?: string[];
}
export interface Edition { id: string; title: string | null; urn: string | null; language: string | null; editors: string[] }
export interface LexiconEntry { id: string; headword: string | null; definition: string | null; lexicon: string | null; passages: string[]; passage_count: number }
export interface Sentence { id: string; citation: string | null; document: string | null; sentence_text: string | null; text_withheld: boolean }
export interface Paged<T> { total: number; items: T[] }
/** What a work or author page shares with a record page: where it comes from and how to cite it. */
export interface Sourced { dataset?: Dataset | null; rights?: Rights; cite?: Citation; citation?: string; uri?: string | null; timeline?: Timeline }
export interface Work extends Sourced {
  id: string; title: string; author: { id: string | null; name: string | null }; urn: string | null; language: string | null;
  counts: WorkRow["counts"];
  editions: Paged<Edition>; papyri: Paged<Papyrus>; places: WorkPlace[]; lexicon: Paged<LexiconEntry>; treebank: Paged<Sentence>;
}
export interface Author extends Sourced {
  id: string; ids?: string[]; name: string; counts: WorkRow["counts"]; works: WorkRow[]; work_total: number; places: WorkPlace[];
  papyri: Paged<Papyrus> & { via_work: number; located: number };
  /** The person records that are this author. */
  persons?: PersonRow[];
}
export type WorkEvidenceKind = "papyri" | "lexicon" | "treebank" | "editions";
export interface EvidencePage<T> {
  total: number; offset: number; limit: number; items: T[];
  refs?: { ref: string; count: number }[]; source?: { dataset: string | null; licence: string | null; export_policy: string | null } | null;
}
export interface AuthorRow {
  id: string; ids: string[]; name: string; papyri: number; works: number; evidence: number;
  /** Set when another author has the same name: the catalogue identifier that tells them apart. */
  catalogue_id?: string | null;
}
export interface TextsPage<T> { kind: "authors" | "works"; total: number; offset: number; limit: number; dated: boolean; items: T[] }
export interface BrowseItem {
  id: string; subtype: string; family: FamilyId; title: string; subtitle: string | null;
  start_year: number | null; end_year: number | null; periods: string[]; text_withheld: boolean;
  placed: "findspot" | "culture" | "none"; places: { id: string; title: string }[]; props: Record<string, string>;
  origin?: string | null; mints?: number;
}
export interface BrowsePage { family: FamilyId; total: number; offset: number; limit: number; items: BrowseItem[] }
export interface MintFinds {
  mint: { id: string; label: string }; available: boolean; coins: number; hoards: number; unplaced: number;
  /** A place with finds, or (`find`) one find drawn at its own coordinates because no place is linked to it. */
  places: { id: string; title: string; lat: number; lon: number; coins: number; hoards: number; find?: boolean }[];
}
export interface FacetValue { value: string; label: string; count: number }
export interface Facets { generation: string; family: FamilyId; kinds: Record<string, FacetValue[]>; datasets: { id: string; count: number }[] }
export interface PointsPage { generation: string; rows: [string, FamilyId, number, number, string][]; total: number; truncated: boolean }
export interface AboutDataset extends Dataset {
  description: string | null; record_types: Record<string, number>; linked_records: number; attributed_only: number;
  links: Record<string, number>; dated: number; in_period: number; withheld: number;
}
export interface About {
  generation: string; datasets: AboutDataset[]; methods: Record<string, number>; near_km: { max: number | null; median: number | null };
  edges: Record<string, number>; places_with_evidence: number; places_without_coordinates: number; periods: number;
}

/** What the filter bar selects; applies to the map, the tabs and place pages. */
export interface Filter { period: string; from: string; to: string; fam: string; facet: string; ds: string }
export const NO_FILTER: Filter = { period: "", from: "", to: "", fam: "", facet: "", ds: "" };
export const isFiltered = (f: Filter) => !!(f.period || f.from || f.to || f.fam || f.facet || f.ds);
export const isDated = (f: Filter) => !!(f.period || f.from || f.to);

export class AtlasApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

/** Responses already on their way from the bootstrap call, by API path. */
const primed = new Map<string, Promise<unknown>>();

/**
 * One GET. The first page's answers come from the bootstrap; anything else is
 * answered from memory when this page has already asked for the path (the
 * generation never changes; see apiCache.ts). `signal` releases the caller;
 * the request itself completes and its answer is kept.
 */
async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const ready = primed.get(path);
  if (ready) {
    try { return await ready as T; } catch { primed.delete(path); /* fall through to a normal request */ }
  }
  return remember(path, () => fetchJson<T>(path), signal);
}

/**
 * A GET for the page a link opened: its answer may have come inlined with the page (`takePage`).
 * It is then kept under the same path, so a later visit finds it in memory as if it had been fetched.
 */
function getPage<T>(view: string, pageId: string, path: string, signal?: AbortSignal, filter?: Record<string, string | undefined | null>): Promise<T> {
  const inlined = takePage<T>(view, pageId, filter);
  if (inlined !== null) return remember(path, () => Promise.resolve(inlined), signal);
  return get<T>(path, signal);
}

export async function fetchJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await fetch(tagged(path), { signal, headers: { Accept: "application/json" } });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new AtlasApiError("The Atlas service could not be reached.", 0);
  }
  if (!response.ok) {
    let detail = `The Atlas service answered ${response.status}.`;
    try {
      const body = await response.json() as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* keep the status message */ }
    throw new AtlasApiError(detail, response.status);
  }
  return await response.json() as T;
}

/* ---------- provenance findings: a read-only folder, not the graph (services/atlas/findings.py) ---------- */

/** What a CC BY image carries, and every page shows with it. No other image has these. */
export interface ImageCredit { credit?: string; source_url?: string; licence_url?: string; change?: string }
export interface FindingImage extends ImageCredit { file: string; url?: string; rights: string; source: string; caption: string }
export interface FindingCard {
  naid: string; url: string; series: string; number: string | null; subject: string | null; classification: string | null;
  depot: string | null; size: string | null; size_text: string | null; range: boolean; text: string | null; images: FindingImage[];
}
export interface FindingStep { text: string; date: string | null; uncertain: boolean; used: boolean }
export interface FindingSide {
  label: string; ref: string | null; url: string | null; url_label?: string; says: string;
  quotes: { text: string; lang: string; where: string | null }[];
  facts: [string, string | number][]; cards: FindingCard[]; images: FindingImage[];
  others: { label: string; ref: string; url: string; title: string | null; artist: string | null; images: FindingImage[] }[];
  other_numbers?: { number: string; sentence: string; lang: string }[];
  steps?: FindingStep[];
}
export interface CheckOutcomes { finding: number; pass: number; could_not_check: number; out_of_scope: number }
export interface CheckInfo {
  key: string; slug: string; name: string; question: string; compares: string[]; caution: string; coverage: boolean;
  counts: CheckOutcomes; asked: number; decided: number; could_not_check: { reason: string; count: number }[]; out_of_scope_reason: string | null;
}
export interface FindingRow { id: string; check: string; artifact: string; title: string; artist: string | null; summary: string; image: FindingImage | null }
export type FindingDecision = "unreviewed" | "confirmed" | "needs_research" | "not_applicable";
export interface FindingReview {
  decision: FindingDecision;
  note: string;
  reviewer: string;
  user_id?: string;
  updated_at: string | null;
}
export interface Finding extends Omit<FindingRow, "image"> {
  note: string | null; sides: FindingSide[]; related?: { finding: string; text: string; note: string }[];
  window?: { from: number; to: number; open: [number, number][] };
  check_info: CheckInfo; lead: string; machine_reading: string; generation: string;
  review?: FindingReview;
}
export interface FindingsSummary {
  generation: string; exported_at: string; lead: string; hand_read: string; machine_reading: string; photo_link_label: string;
  records: { label: string; count: number }[]; checks: CheckInfo[]; findings: number; artifacts: number; photo_links: number;
  start_with: Omit<Finding, "check_info" | "lead" | "machine_reading" | "generation"> | null;
}
export interface FindingsPage {
  total: number; offset: number; limit: number;
  items: (FindingRow & { decision?: FindingDecision; reviewer?: string; user_id?: string; review_note?: string; review_updated_at?: string | null })[];
  matched?: number;
  by_check?: Record<string, number>;
  by_decision?: Record<FindingDecision, number>;
}
export interface PhotoLink {
  id: string; qid: string; number: string; url: string; title: string; artist: string | null; label: string;
  item_image: FindingImage | null; photos: FindingImage[]; artifact: string | null;
}
export interface PhotoLinksPage { total: number; offset: number; limit: number; items: PhotoLink[]; label: string }
export interface ArtifactCheck { check: string; name: string; outcome: "finding" | "pass" | "could_not_check" | "out_of_scope"; reason: string; finding?: string | null; caution: string; decided: number; asked: number }
export interface ArtifactView {
  id: string; kind: string; title: string; artist: string | null; source: { name: string; ref: string | null; url: string | null };
  image: FindingImage | null; image_note?: string | null; facts: [string, string | number][];
  links: { label: string; ref: string; url: string | null; artifact?: string | null }[];
  provenance: { kind: "text"; label: string; lang: string; text: string | null } | { kind: "steps"; label: string; steps: FindingStep[] }
    | { kind: "records"; label: string; number: string; cards: FindingCard[]; other_cards: { number: string | null; subject: string | null; url: string }[] };
  checks: ArtifactCheck[]; findings: string[]; finding_summaries: Record<string, string>; photo_links: PhotoLink[];
  lead: string; machine_reading: string; generation: string; photo_link_label: string;
}

export type MatchDecision = "unreviewed" | "verified" | "rejected" | "disputed";
export type MatchKind = "visual_candidate" | "candidate_match";
export interface MatchQueueSide {
  id: string;
  kind: string;
  kind_label: string;
  title: string;
  artist: string;
  source: { name: string; ref: string; url: string; licence: string };
  picture_file: string;
  image_url?: string;
  fields: { label: string; value: string }[];
}
export interface MatchQueueItem {
  link_id: string;
  link_type: MatchKind;
  tier: string;
  identifier_kind: string;
  identifier_value: string;
  disputed: boolean;
  why: string;
  decision: MatchDecision;
  note: string;
  reviewer: string;
  user_id?: string;
  akmon_synced: boolean;
  updated_at: string | null;
  a: MatchQueueSide;
  b: MatchQueueSide;
}
export interface MatchQueuePage {
  enabled: boolean;
  total: number;
  offset: number;
  limit: number;
  counts_by_kind: Record<MatchKind, number>;
  counts_by_decision: Record<MatchDecision, number>;
  counts_by_pair?: Record<string, number>;
  items: MatchQueueItem[];
}
export interface TriageActivityEvent {
  id: number;
  queue_kind: "visual_candidate" | "candidate_match" | "finding" | "ocr" | string;
  target_id: string;
  decision: string;
  note: string;
  title: string;
  artist: string;
  created_at: string | null;
}
export interface TriageMyActivity {
  signed_in: boolean;
  user: { id: string; email: string; display_name: string; role: string } | null;
  counts: { visual_candidate: number; candidate_match: number; finding: number; ocr: number; total: number };
  recent: TriageActivityEvent[];
}

export const provenance = {
  summary: (signal?: AbortSignal) => fetchJson<FindingsSummary>("/api/atlas/provenance/summary", signal),
  findings: (p: { check: string; q: string; status?: string; mine?: number; offset: number; limit: number }, signal?: AbortSignal) =>
    fetchJson<FindingsPage>(`/api/atlas/provenance/findings?${query(p)}`, signal),
  finding: (id: string, signal?: AbortSignal) => fetchJson<Finding>(`/api/atlas/provenance/findings/${encodeURIComponent(id)}`, signal),
  decideFinding: async (
    findingId: string,
    payload: { decision: FindingDecision; note?: string },
  ): Promise<{ ok: boolean; review: FindingReview & { finding_id: string } }> => {
    const r = await fetch(`/api/atlas/provenance/findings/${encodeURIComponent(findingId)}/review`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!r.ok) {
      let detail = `HTTP ${r.status}`;
      try {
        const body = (await r.json()) as { detail?: string };
        if (body.detail) detail = body.detail;
      } catch {
        const txt = await r.text().catch(() => "");
        if (txt) detail = txt;
      }
      throw new AtlasApiError(detail, r.status);
    }
    return r.json();
  },
  triageActivity: (signal?: AbortSignal) => fetchJson<TriageMyActivity>("/api/atlas/provenance/triage/my-activity", signal),
  artifact: (id: string, signal?: AbortSignal) => fetchJson<ArtifactView>(`/api/atlas/provenance/artifacts/${encodeURIComponent(id)}`, signal),
  photoLinks: (p: { offset: number; limit: number }, signal?: AbortSignal) =>
    fetchJson<PhotoLinksPage>(`/api/atlas/provenance/photo-links?${query(p)}`, signal),
  imageUrl: (file: string) => `/api/atlas/provenance/images/${encodeURIComponent(file)}`,
  matchQueue: (p: { kind: string; decision: string; pair?: string; mine?: number; q: string; offset: number; limit: number }, signal?: AbortSignal) =>
    fetchJson<MatchQueuePage>(`/api/atlas/provenance/match-queue?${query(p)}`, signal),
  decideMatch: async (
    linkId: string,
    payload: { decision: MatchDecision; note?: string; reviewer?: string },
  ): Promise<{ ok: boolean; review: { link_id: string; decision: MatchDecision; note: string; reviewer: string; user_id?: string; akmon_synced: boolean; updated_at: string | null } }> => {
    const r = await fetch(`/api/atlas/provenance/match-queue/${encodeURIComponent(linkId)}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!r.ok) {
      let detail = `HTTP ${r.status}`;
      try {
        const body = (await r.json()) as { detail?: string };
        if (body.detail) detail = body.detail;
      } catch {
        const txt = await r.text().catch(() => "");
        if (txt) detail = txt;
      }
      throw new AtlasApiError(detail, r.status);
    }
    return r.json();
  },
};

/* ---------- the provenance workbench: read-only records and the shortlist (services/atlas/workbench.py) ---------- */

/** An image held in the folder (`file`) or shown from the National Archives at full size (`url`). */
export interface RecordImage extends ImageCredit { file?: string; url?: string; rights: string; source: string; caption: string }
export interface RecordSource { name: string; ref: string | null; url: string | null; url_label?: string; series?: string }
export interface RecordField { label: string; value: string; lang?: string }
export interface RecordNumber { kind: string; norm: string; verbatim: string; how: "stated" | "extracted" | "machine" | "link"; sentence?: string }
export interface ChainStep {
  date: string | null; year: number | null; text: string; party: string | null; role: string | null; place: string | null; event: string | null;
  dealer: boolean; uncertain: boolean; rests_on: string; lang?: string;
}
export interface ChainGap { from: number; to: number; years: number; undated_between: number }
export interface RecordChain { kind: "steps" | "sentences"; label: string; lang?: string; entries: ({ step: ChainStep; gap?: undefined } | { gap: ChainGap; step?: undefined })[] }
/** A name on the 1945-46 list as a record gives it. `mark` is there only for someone the report records as persecuted. */
export interface RecordMention {
  name: string; as_written: string | null; role: string | null; sentence: string | null; found_in: string | null; period: string | null; citation: string;
  uncertain_entry: boolean; persecuted: boolean; mark?: string;
}
export interface RecordCheck { check: string; name: string; outcome: "finding" | "pass" | "could_not_check" | "out_of_scope"; reason: string; finding: string | null; on: string | null; mentions?: RecordMention[] }
export interface RecordMatch { type: "number" | "text" | "link"; kind?: string; verbatim?: string | null; how?: string; how_words?: string; sentence?: string | null; where?: string; snippet?: string }
export interface RecordRow { id: string; kind: string; title: string; artist: string | null; source: RecordSource; thumb: RecordImage | null; match: RecordMatch | null }
export interface LinkGroupView { key: string; kind: string; number: string | null; title: string; total: number; machine: boolean; note: string | null; own_how: string | null; label?: string; items: RecordRow[] }
export interface RecordMeta { generation: string; exported_at: string; lead: string; machine_reading: string; photo_link_label: string; kinds: { kind: string; label: string; count: number }[] }
export interface ProvRecord {
  id: string; kind: string; kind_label: string; title: string; artist: string | null; source: RecordSource; fields: RecordField[]; numbers: RecordNumber[];
  images: RecordImage[]; image_note: string | null; reading: { image: number; text: string }[]; chain: RecordChain | null; checks: RecordCheck[]; unit: string | null;
  links: LinkGroupView[]; findings: string[]; meta: RecordMeta;
}
export interface SearchAnswer { q: string; kind: string; reads_as: string | null; numbers: RecordRow[]; text: RecordRow[]; text_total: number; offset: number; limit: number; kinds: Record<string, number>; meta: RecordMeta }
export type CompareHead = Pick<ProvRecord, "id" | "kind" | "kind_label" | "title" | "artist" | "source" | "images" | "image_note" | "reading" | "checks" | "numbers">;
export interface CompareRow { key: string; label: string; cells: string[][]; state: "same" | "overlap" | "differs" | "one" | "close" | "far"; state_words: string; groups: (string | null)[] }
export interface CompareAnswer { records: CompareHead[]; rows: CompareRow[]; timeline: { year: number | null; cells: ChainStep[][] }[]; chains: boolean[]; meta: RecordMeta }
export interface ShortlistItem { key: string; type: "record" | "comparison"; ids: string[]; title: string | null; note: string; added_at: string; updated_at: string; records: RecordRow[]; missing: string[] }
export interface ShortlistAnswer { enabled: boolean; items: ShortlistItem[]; generation?: string }

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!response.ok) {
    const detail = await response.json().then(d => (d as { detail?: string }).detail).catch(() => null);
    throw new Error(detail || `The change was refused (${response.status}).`);
  }
  return await response.json() as T;
}

export const workbench = {
  search: (p: { q: string; kind: string; offset: number; limit: number }, signal?: AbortSignal) =>
    fetchJson<SearchAnswer>(`/api/atlas/provenance/search?${query(p)}`, signal),
  record: (id: string, signal?: AbortSignal) => fetchJson<ProvRecord>(`/api/atlas/provenance/records/${id.split("/").map(encodeURIComponent).join("/")}`, signal),
  compare: (ids: string[], signal?: AbortSignal) => fetchJson<CompareAnswer>(`/api/atlas/provenance/compare?${query({ ids: ids.join(",") })}`, signal),
  findingRecords: (finding: string, signal?: AbortSignal) => fetchJson<{ ids: string[] }>(`/api/atlas/provenance/finding-records/${encodeURIComponent(finding)}`, signal),
  shortlist: (signal?: AbortSignal) => fetchJson<ShortlistAnswer>("/api/atlas/provenance/shortlist", signal),
  change: (body: { op: "add"; ids: string[]; note?: string } | { op: "note"; key: string; note: string } | { op: "remove"; key: string }) =>
    postJson<{ key: string }>("/api/atlas/provenance/shortlist", body),
};

export const query = (params: Record<string, string | number | undefined | null>) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => [k, String(v)])).toString();

export const filterParams = (f: Filter, withFamilies = true) =>
  ({ period: f.period, start: f.from, end: f.to, fam: withFamilies ? f.fam : "", facet: f.facet, dataset: f.ds });
const id = encodeURIComponent;

export interface Bootstrap {
  /** What to send back as `g=` so the browser may keep later answers (apiCache.ts). */
  cache_tag?: string;
  generation: string; config: Omit<AtlasConfig, "generation">; map: Omit<RawMap, "generation">;
  totals: Omit<FilterTotals, "generation">; labels: { fields: string[]; rows: [string, number, number, number][] };
}

const path = (base: string, params: Record<string, string | number | undefined | null>) => {
  const q = query(params);
  return q ? `${base}?${q}` : base;
};
const mapPath = (f: Filter) => path("/api/atlas/map", filterParams(f));
const totalsPath = (f: Filter) => path("/api/atlas/totals", filterParams(f));
export const bootstrapPath = (f: Filter) => path("/api/atlas/bootstrap", filterParams(f));

/**
 * One request for everything the first paint needs (config, map, totals,
 * labels), started by index.html before the scripts load when it can be.
 * The calls the views make for these paths are then answered from it.
 */
export function startBootstrap(f: Filter, take: <T>(url: string) => Promise<T | null> | null): Promise<Bootstrap> {
  const url = bootstrapPath(f);
  const early = take<Bootstrap>(url);
  const boot = (early ? early.then(b => b ?? fetchJson<Bootstrap>(url)) : fetchJson<Bootstrap>(url));
  boot.then(b => setTag(b.cache_tag), () => { /* no tag: later answers are simply not kept by the browser */ });
  const part = <T>(pick: (b: Bootstrap) => T) => boot.then(pick);
  primed.set("/api/atlas/config", part(b => ({ generation: b.generation, ...b.config })));
  primed.set(mapPath(f), part(b => ({ generation: b.generation, ...b.map })));
  primed.set(totalsPath(f), part(b => ({ generation: b.generation, ...b.totals })));
  primed.set("/api/atlas/labels", part(b => ({ generation: b.generation, ...b.labels })));
  for (const p of primed.values()) p.catch(() => { /* consumers fall back to their own request */ });
  return boot;
}

interface RawMap { generation: string; fields: string[]; rows: unknown[][]; count: number; total: number; with_evidence: number }

/** Compact map rows (one array per place) into objects. */
export function decodeMap(raw: RawMap): MapPage {
  const at = Object.fromEntries(raw.fields.map((f, i) => [f, i]));
  const places = raw.rows.map(row => {
    const counts = Object.fromEntries(MAP_FAMILIES.map(f => [f, Number(row[at[f]] ?? 0)])) as Record<FamilyId, number>;
    counts.other = 0;
    return {
      id: String(row[at.id]), name: String(row[at.name]), lat: Number(row[at.lat]), lon: Number(row[at.lon]),
      precise: !!row[at.precise], uncertain: !!row[at.uncertain], counts,
      // Records only: the literary works named by a place's papyri are not records of their own.
      total: RECORD_FAMILIES.reduce((s, f) => s + counts[f], 0),
      attributed: Number(row[at.attributed] ?? 0), sources: Number(row[at.sources] ?? 0),
      parent: (row[at.parent] as string | null) ?? null,
    };
  });
  return { generation: raw.generation, places, count: raw.count, total: raw.total, withEvidence: raw.with_evidence };
}

export const api = {
  config: (signal?: AbortSignal) => get<AtlasConfig>("/api/atlas/config", signal),
  map: (f: Filter, limit?: number, signal?: AbortSignal) =>
    (primed.has(mapPath(f)) ? get<RawMap>(mapPath(f), signal) : get<RawMap>(path("/api/atlas/map", { ...filterParams(f), limit }), signal)).then(decodeMap),
  totals: (f: Filter, signal?: AbortSignal) => get<FilterTotals>(totalsPath(f), signal),
  facets: (family: FamilyId, f: Filter, signal?: AbortSignal) =>
    get<Facets>(`/api/atlas/facets?${query({ family, period: f.period, start: f.from, end: f.to, facet: f.facet, dataset: f.ds })}`, signal),
  // Not kept: every map move at a close zoom asks for another box, and a superseded one is cancelled.
  /** What the map shows inside a box: its timeline (broad dates spread), distinct records per type, and the periods to name. */
  viewSummary: (bbox: [number, number, number, number], f: Filter, signal?: AbortSignal) =>
    get<ViewSummary>(`/api/atlas/timeline/view?${query({ bbox: bbox.join(","), ...filterParams(f) })}`, signal),
  points: (bbox: number[], f: Filter, signal?: AbortSignal) =>
    fetchJson<PointsPage>(`/api/atlas/points?${query({ bbox: bbox.map(v => v.toFixed(4)).join(","), ...filterParams(f) })}`, signal),
  labels: (signal?: AbortSignal) => get<{ rows: [string, number, number, number][] }>("/api/atlas/labels", signal),
  about: (signal?: AbortSignal) => get<About>("/api/atlas/about", signal),
  lookup: (q: string, signal?: AbortSignal) => get<Lookup>(`/api/atlas/lookup?${query({ q })}`, signal),
  search: (q: string, subtype: string | null, offset: number, signal?: AbortSignal, limit = 20) =>
    get<SearchPage>(`/api/atlas/search?${query({ q, subtype, offset, limit })}`, signal),
  searchTotal: (q: string, subtype: string, signal?: AbortSignal) =>
    get<{ total: number | null; basis: string | null }>(`/api/atlas/search/total?${query({ q, subtype })}`, signal),
  searchCounts: (q: string, signal?: AbortSignal) => get<SearchCounts>(`/api/atlas/search/counts?${query({ q })}`, signal),
  record: (rid: string, signal?: AbortSignal) =>
    getPage<{ generation: string; record: AtlasRecord }>("record", rid, `/api/atlas/records/${id(rid)}`, signal),
  links: (rid: string, group: Pick<LinkGroup, "edge_type" | "direction" | "subtype">, offset: number, signal?: AbortSignal) =>
    get<{ total: number; offset: number; items: LinkItem[] }>(`/api/atlas/links?${query({ id: rid, edge: group.edge_type, dir: group.direction, subtype: group.subtype, offset, limit: PAGE })}`, signal),
  /** A place's summary; with `list`, also the first page of that record list (one round trip). */
  placeSummary: (place: string, f: Filter, signal?: AbortSignal, list?: { family: string; sort: string; q: string }) =>
    (!list || list.family || list.q || (list.sort && list.sort !== "date")
      ? get<PlaceSummary>(path(`/api/atlas/places/${id(place)}/summary`, { ...filterParams(f), ...(list ? { family: list.family, sort: list.sort || "date", q: list.q } : {}) }), signal)
      : getPage<PlaceSummary>("place", place, path(`/api/atlas/places/${id(place)}/summary`, { ...filterParams(f), sort: "date" }), signal, filterParams(f))),
  placeRecords: (place: string, family: string, f: Filter, opts: { offset: number; sort: string; q: string }, signal?: AbortSignal) =>
    get<PlaceRecordsPage>(`/api/atlas/places/${id(place)}/records?${query({ family, ...filterParams(f, false), offset: opts.offset, sort: opts.sort, q: opts.q, limit: PAGE })}`, signal),
  work: (wid: string, signal?: AbortSignal) => getPage<{ generation: string; work: Work }>("work", wid, `/api/atlas/works/${id(wid)}`, signal),
  author: (aid: string, signal?: AbortSignal) => getPage<{ generation: string; author: Author }>("author", aid, `/api/atlas/authors/${id(aid)}`, signal),
  authorPapyri: (aid: string, opts: ListOpts, signal?: AbortSignal) =>
    get<EvidencePage<Papyrus>>(`/api/atlas/authors/${id(aid)}/papyri?${query({ ...opts, limit: PAGE })}`, signal),
  authorWorks: (aid: string, opts: ListOpts, signal?: AbortSignal) =>
    get<EvidencePage<WorkRow>>(`/api/atlas/authors/${id(aid)}/works?${query({ q: opts.q, offset: opts.offset, limit: PAGE })}`, signal),
  workEvidence: <T>(wid: string, kind: WorkEvidenceKind, opts: ListOpts & { ref?: string }, signal?: AbortSignal) =>
    get<EvidencePage<T>>(`/api/atlas/works/${id(wid)}/evidence?${query({ kind, ...opts, limit: PAGE })}`, signal),
  texts: <T>(kind: "authors" | "works", f: Filter, opts: ListOpts, signal?: AbortSignal) =>
    get<TextsPage<T>>(`/api/atlas/texts?${query({ kind, ...filterParams(f, false), ...opts, limit: PAGE })}`, signal),
  browse: (family: FamilyId, f: Filter, opts: ListOpts, signal?: AbortSignal) =>
    get<BrowsePage>(`/api/atlas/browse/${family}?${query({ ...filterParams(f, false), ...opts, limit: PAGE })}`, signal),
  browseTimeline: (family: FamilyId, f: Filter, signal?: AbortSignal) =>
    get<{ generation: string; timeline: Timeline } & Timeline>(`/api/atlas/browse/${family}/timeline?${query({ ...filterParams(f, false) })}`, signal).then(r => r.timeline ?? r as Timeline),
  mintFinds: (concept: string, signal?: AbortSignal) => get<MintFinds>(`/api/atlas/mints/${id(concept)}/finds`, signal),
  /** Every value of one kind of record property, with its count, page by page. */
  values: (family: FamilyId, kind: string, f: Filter, opts: ListOpts, signal?: AbortSignal) =>
    get<ValuePage>(`/api/atlas/values?${query({ family, kind, ...filterParams(f, false), q: opts.q, sort: opts.sort, offset: opts.offset, limit: PAGE })}`, signal),
  findPoints: (family: FamilyId, f: Filter, signal?: AbortSignal) =>
    get<FindPoints>(`/api/atlas/finds/${family}/points?${query({ ...filterParams(f, false) })}`, signal),
  /** `f`: only its dates apply (people are not records, so the other filters say nothing about them). */
  people: (group: string, opts: ListOpts, signal?: AbortSignal, f?: Filter) =>
    get<PeoplePage>(`/api/atlas/people?${query({ group, q: opts.q, sort: opts.sort, offset: opts.offset, limit: PAGE,
      start: f?.from, end: f?.to, period: f && !f.from && !f.to ? f.period : "" })}`, signal),
  /** Two records side by side, with the candidate link between them and the model's latest verdict. */
  sameObjectPair: (a: string, b: string, signal?: AbortSignal) =>
    get<{ generation: string; pair: PairView }>(`/api/atlas/same-object/pair?${query({ a, b })}`, signal).then(r => r.pair),
  /** Open suggested pairs, unclear first, then by score. */
  sameObjectQueue: (band: string, sources: string, offset: number, signal?: AbortSignal) =>
    get<QueuePage>(`/api/atlas/same-object/queue?${query({ band, sources, offset, limit: PAGE })}`, signal),
  placePeople: (place: string, opts: ListOpts, signal?: AbortSignal) =>
    get<Paged<PersonRow>>(`/api/atlas/places/${id(place)}/people?${query({ q: opts.q, offset: opts.offset, limit: PAGE })}`, signal),
};
/** Every list is paged the same way. */
export const PAGE = 25;
export interface ListOpts { q?: string; sort?: string; offset: number }

const toYear = (value: unknown) => {
  const n = typeof value === "number" ? value : typeof value === "string" && value.trim() !== "" ? Number(value) : NaN;
  return Number.isFinite(n) ? Math.round(n) : null;
};

/** Years a date range spans (BCE negative, no year 0), or null without both ends. */
export function dateSpan(start: unknown, end: unknown): number | null {
  const a = toYear(start), b = toYear(end);
  if (a === null || b === null) return null;
  return Math.abs(b - a) + 1 - (a < 0 && b > 0 ? 1 : 0);
}
/** A range wide enough that it is not a date for the thing itself (a culture's or a period's span): 500 years or more. */
export const BROAD_YEARS = 500;
export const isBroad = (start: unknown, end: unknown) => (dateSpan(start, end) ?? 0) >= BROAD_YEARS;

/** One signed year as "300 BCE" or "41 CE" (BCE negative, no year 0). */
export const yearLabel = (n: number) => n < 0 ? `${-n} BCE` : `${n} CE`;

/** "300–200 BCE", "41–68 CE", "31 BCE – 14 CE" from signed years. */
/** "3rd century BCE", "1st–7th century CE", "3rd century BCE – 2nd century CE": whole centuries, as a reader says them. */
export function centuryRange(start: number, end: number): string {
  const ord = (n: number) => `${n}${n % 100 >= 11 && n % 100 <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th"}`;
  const c = (y: number) => y < 0 ? { n: Math.floor((-y - 1) / 100) + 1, era: "BCE" } : { n: Math.floor((Math.max(1, y) - 1) / 100) + 1, era: "CE" };
  const a = c(start), b = c(end);
  if (a.era === b.era) return a.n === b.n ? `${ord(a.n)} century ${a.era}` : a.era === "BCE" ? `${ord(a.n)}–${ord(b.n)} century BCE` : `${ord(a.n)}–${ord(b.n)} century CE`;
  return `${ord(a.n)} century BCE – ${ord(b.n)} century CE`;
}
export function yearRange(start: unknown, end: unknown, text?: string | null): string {
  const a = toYear(start), b = toYear(end);
  if (a !== null && b !== null) {
    if (a === b) return yearLabel(a);
    if (a < 0 && b < 0) return `${-a}–${-b} BCE`;
    if (a > 0 && b > 0) return `${a}–${b} CE`;
    return `${yearLabel(a)} – ${yearLabel(b)}`;
  }
  if (a !== null) return `from ${yearLabel(a)}`;
  if (b !== null) return `until ${yearLabel(b)}`;
  return text || "";
}

/** The period, years and record property of a filter, in words. */
export function filterLabel(f: Filter, periods: Period[], families?: Family[]): string {
  const parts: string[] = [];
  if (f.period) parts.push(periods.find(p => p.id === f.period)?.short || "Period");
  const a = toYear(f.from), b = toYear(f.to);
  if (a !== null || b !== null) parts.push(a !== null && b !== null ? yearRange(a, b) : a !== null ? `from ${yearLabel(a)}` : `until ${yearLabel(b as number)}`);
  if (f.fam && families) parts.push(f.fam.split(",").map(x => families.find(fam => fam.id === x)?.label || x).join(", "));
  for (const x of facetList(f.facet)) parts.push(facetLabel(x));
  if (f.ds) parts.push(shortDataset(f.ds));
  return parts.join(" · ");
}

/** "subject:Vertrag" -> "contract (Vertrag)", "lang:xpu" -> "Punic". */
export function facetLabel(facet: string): string {
  const [kind, ...rest] = facet.split(":");
  const value = rest.join(":");
  if (kind === "lang") return LANGUAGE_NAMES[value] || value;
  if (kind === "kind") return value === "literary" ? "Literary papyri" : value === "documentary" ? "Documentary papyri" : value;
  if (kind === "subject") return SUBJECT_GLOSS[value] ? `${SUBJECT_GLOSS[value]} (${value})` : value;
  if (kind === "placed") return PLACED[value] || value;
  if (kind === "doc") return DOCUMENTED[value] || value;
  if (kind === "acq") return `Acquired by ${(ACQUIRED[value] || value).toLowerCase()}`;
  if (kind === "acquired") return `Acquired in the ${value}`;
  if (kind === "from") return `Acquired from ${value}`;
  if (kind === "party") return `Names ${value}`;
  if (kind === "mint") return `Mint: ${value}`;
  if (kind === "authority") return `Authority: ${value}`;
  return value;
}
/** The kinds of record property the filter bar offers as a select, with their labels. */
export const FACET_KINDS: Record<string, string> = {
  kind: "Literary or documentary", subject: "Subject", lang: "Language", culture: "Culture", class: "Object type",
  artist: "Artist", placed: "Place link", doc: "Documented before 1970", acq: "Acquisition", party: "Party named",
  mint: "Mint", authority: "Authority",
};
export const DOCUMENTED: Record<string, string> = { true: "Documented before 1970", false: "Not documented before 1970", unknown: "No dated provenance" };
export const ACQUIRED: Record<string, string> = { purchase: "Purchase", gift: "Gift", bequest: "Bequest", excavation: "Excavation", exchange: "Exchange", transfer: "Transfer", unknown: "Not stated" };
/** Several record properties are one string joined by "~" (all must hold). */
export const facetList = (facet: string) => facet ? facet.split("~").filter(Boolean) : [];
export const facetOfKind = (facet: string, kind: string) => facetList(facet).find(x => x.startsWith(`${kind}:`)) || "";
/** Set, replace or clear the property of one kind, keeping the others. */
export function withFacet(facet: string, kind: string, value: string): string {
  const rest = facetList(facet).filter(x => !x.startsWith(`${kind}:`));
  return (value ? [...rest, value] : rest).join("~");
}
const PLACED: Record<string, string> = { findspot: "Linked by find place", culture: "Placed by culture or style", none: "No place link" };
export const LANGUAGE_NAMES: Record<string, string> = {
  grc: "Ancient Greek", la: "Latin", lat: "Latin", xly: "Elymian", scx: "Sicel", xpu: "Punic", osc: "Oscan",
  he: "Hebrew", heb: "Hebrew", cop: "Coptic", egy: "Egyptian", "egy-Egyd": "Demotic", "egy-Egyh": "Hieratic",
  arc: "Aramaic", ar: "Arabic", ara: "Arabic", xx: "Unknown language", en: "English", de: "German", fr: "French", it: "Italian",
};
/** The same glosses as the service (display.SUBJECT_GLOSS), for labels in the browser. */
const SUBJECT_GLOSS: Record<string, string> = {
  Quittung: "receipt", Geld: "money", Steuern: "taxes", Steuer: "tax", Vertrag: "contract", Liste: "list",
  "Brief (privat)": "letter (private)", "Brief (amtlich)": "letter (official)", "Brief (geschäftlich)": "letter (business)",
  Brief: "letter", Abrechnung: "account", Getreide: "grain", Wein: "wine", Darlehen: "loan", Pacht: "lease",
  Zahlung: "payment", Kauf: "purchase", Verkauf: "sale", Eingabe: "petition", Weizen: "wheat", Lieferung: "delivery",
  Mumienetikett: "mummy label", Eid: "oath", Kopfsteuer: "poll tax", Lohn: "wages", Testament: "will", Miete: "rent",
};

const DATASET_SHORT: Record<string, string> = {
  idp_papyri: "HGV/DDbDP", idp_dclp: "DCLP", isicily_inscriptions: "I.Sicily", met_objects: "The Met",
  open_context: "Open Context", isoarch_isotopes: "IsoArcH", ena_projects: "ENA", neotoma_datasets: "Neotoma",
  pangaea_datasets: "PANGAEA", archaeos_tuff: "Archaeos Tuff", nomisma_concepts: "Nomisma", awmc_geodata: "AWMC",
  ariadne_records: "ARIADNE", palap_shells: "PALAP", pleiades_places: "Pleiades", cts_catalog: "Perseus Catalog",
  perseus_lsj: "LSJ", periodo_periods: "PeriodO", first1k_greek: "First1KGreek", open_greek_corpus: "Open Greek Corpus",
  greek_wordnet: "Ancient Greek WordNet", proiel_treebank: "PROIEL", ud_perseus: "UD Perseus", ud_proiel: "UD PROIEL",
  eulogikon: "Eulogikon", greek_dracor: "GreekDraCor", lagt_work_profiles: "LAGT", pta_manuscripts: "PTA manuscripts",
  crossref_publications: "Crossref", opera_graeca_adnotata: "Opera Graeca Adnotata", noaa_paleo_studies: "NOAA paleoclimate",
  copernicus_dem: "Copernicus DEM", gebco_terrain: "GEBCO",
  cleveland_objects: "Cleveland Museum of Art", artic_objects: "Art Institute of Chicago", getty_objects: "The Getty",
  yale_lux_objects: "Yale University Art Gallery", walters_objects: "The Walters", wikidata_people: "Wikidata",
  coin_hoards: "CoinHoards", chrr_hoards: "Coin Hoards of the Roman Republic", ans_coins: "American Numismatic Society",
  change_site_finds: "CHANGE site finds",
};
/** The short name of a source dataset: 'dataset:isicily_inscriptions' or 'I.Sicily: inscriptions…' -> 'I.Sicily'. */
export function shortDataset(title: string | null | undefined, id?: string): string {
  const key = (id || title || "").replace(/^dataset:/, "");
  if (DATASET_SHORT[key]) return DATASET_SHORT[key];
  const text = title || key;
  return text.split(/[:(]/)[0].trim();
}

export const SUBTYPE_LABELS: Record<string, [string, string]> = {
  papyrus_document: ["Papyrus", "Papyri"], inscription: ["Inscription", "Inscriptions"], museum_object: ["Museum object", "Museum objects"],
  open_context_item: ["Excavation record", "Excavation records"], sample: ["Science sample", "Science samples"],
  bioarchaeological_specimen: ["Isotope specimen", "Isotope specimens"],
  place: ["Place", "Places"], work: ["Work", "Works"], author: ["Author", "Authors"], edition: ["Edition", "Editions"],
  passage: ["Passage", "Passages"], manuscript: ["Manuscript", "Manuscripts"], period: ["Period", "Periods"],
  source_dataset: ["Source", "Sources"], awmc_feature: ["Ancient feature", "Ancient features"],
  person: ["Person", "People"], community: ["Community", "Communities"], institution: ["Institution", "Institutions"],
  nomisma_concept: ["Mint or coin term", "Mints and coin terms"], archaeological_site: ["Site", "Sites"],
  research_dataset: ["Data deposit", "Data deposits"], fieldwork_record: ["Fieldwork record", "Fieldwork records"],
  lexicon_entry: ["Dictionary entry", "Dictionary entries"], treebank_sentence: ["Treebank sentence", "Treebank sentences"],
  wordnet_lemma: ["WordNet lemma", "WordNet lemmas"], wordnet_synset: ["WordNet synset", "WordNet synsets"],
  isotope_measurement: ["Isotope measurement", "Isotope measurements"], shell_sample: ["Shell sample", "Shell samples"],
  taxon_count: ["Taxon count", "Taxon counts"], work_profile: ["Lemmatised text", "Lemmatised texts"],
  coin: ["Coin", "Coins"], coin_hoard: ["Coin hoard", "Coin hoards"], provenance_event: ["Provenance entry", "Provenance entries"],
  publication: ["Publication", "Publications"], period_authority: ["Period gazetteer", "Period gazetteers"],
  open_context_project: ["Excavation project", "Excavation projects"],
};
export const subtypeLabel = (subtype: string, n = 1) => (SUBTYPE_LABELS[subtype] || [subtype.replace(/_/g, " "), subtype.replace(/_/g, " ")])[n === 1 ? 0 : 1];

export const FAMILY_LABELS: Record<FamilyId, string> = {
  papyri: "Papyri", inscriptions: "Inscriptions", objects: "Museum objects", finds: "Excavation records",
  specimens: "Isotope specimens", samples: "Science samples", texts: "Literary works", hoards: "Coin hoards", coins: "Coins",
  other: "Other records",
};
export const FAMILY_SHORT: Record<FamilyId, string> = {
  papyri: "Papyri", inscriptions: "Inscriptions", objects: "Objects", finds: "Excavation", specimens: "Specimens",
  samples: "Samples", texts: "Texts", hoards: "Hoards", coins: "Coins", other: "Other",
};
export const FAMILY_SINGULAR: Record<FamilyId, [string, string]> = {
  papyri: ["papyrus", "papyri"], inscriptions: ["inscription", "inscriptions"], objects: ["museum object", "museum objects"],
  finds: ["excavation record", "excavation records"], specimens: ["isotope specimen", "isotope specimens"],
  samples: ["science sample", "science samples"], texts: ["literary work", "literary works"],
  hoards: ["coin hoard", "coin hoards"], coins: ["coin", "coins"], other: ["other record", "other records"],
};
export const plural = (n: number, [one, many]: [string, string]) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** Relation names as a reader says them, for each direction. */
export const EDGE_LABELS: Record<string, [string, string]> = {
  refers_to_place: ["Places named", "Records naming this place"],
  near_place: ["Found near", "Records found nearby"],
  during_period: ["Dated within", "Records dated within this period"],
  refers_to_work: ["Works named", "Records naming this work"],
  refers_to_author: ["Authors named", "Records naming this author"],
  authored_by: ["Author", "Works"],
  edition_of: ["Edition of", "Editions"],
  excerpt_of: ["Excerpt of", "Treebank sentences"],
  in_passage: ["In passage", "Sentences in this passage"],
  cites_passage: ["Cites passage", "Cited by"],
  has_part: ["Parts", "Part of"],
  contains: ["Contains", "Contained in"],
  found_at: ["Found at site", "Found here"],
  defines: ["Defines", "Defined by"],
  describes: ["Describes", "Described by"],
  has_lexicon_entry: ["Dictionary entry", "Lemma of"],
  broader: ["Broader", "Narrower"],
  held_by: ["Held by", "Objects held"],
  provenance_of: ["Provenance of", "Provenance entries"],
  involves_party: ["Parties", "Named in provenance entries"],
  has_mint: ["Mints", "Struck at this mint"],
  has_authority: ["Issuing authorities", "Issued under this authority"],
  part_of_hoard: ["Hoard", "In this hoard"],
  mentions_person: ["People named", "Named in"],
  affiliated_with: ["Affiliated with", "Affiliated"],
  associated_place: ["Places", "Tied to this place"],
  same_as: ["Same as", "Same as"],
};
export const edgeLabel = (edge: string, direction: "out" | "in") =>
  (EDGE_LABELS[edge] || [edge.replace(/_/g, " "), `${edge.replace(/_/g, " ")} (incoming)`])[direction === "out" ? 0 : 1];

/** Why a linked record is shown: the relation plus its distance or overlap. */
export function linkReason(edge: string, item: Pick<LinkItem, "distance_km" | "overlap_fraction"> & { basis?: string }): string | null {
  if (item.basis === "culture") return "by culture or style";
  if (edge === "near_place" && item.distance_km !== null) return `${formatKm(item.distance_km)} away`;
  if (edge === "during_period" && item.overlap_fraction !== null) return `${Math.round(item.overlap_fraction * 100)}% overlap`;
  return null;
}
export const formatKm = (km: number) => km < 1 ? `${Math.round(km * 1000)} m` : `${km.toFixed(km < 10 ? 1 : 0)} km`;
/** "328 m" for one distance, "0.3–4.1 km" for a range. */
export const formatKmRange = (a: number, b: number) => Math.abs(a - b) < 0.05 ? formatKm(a) : `${formatKm(a)} to ${formatKm(b)}`;

/** The family a record id's subtype belongs to, for colouring. */
export const FAMILY_OF: Record<string, FamilyId> = {
  papyrus_document: "papyri", inscription: "inscriptions", museum_object: "objects", open_context_item: "finds",
  sample: "samples", bioarchaeological_specimen: "specimens", work: "texts", author: "texts", edition: "texts",
  lexicon_entry: "texts", treebank_sentence: "texts", passage: "texts", coin_hoard: "hoards", coin: "coins",
};

/**
 * The map families this graph holds records of. A graph version without coin hoards does
 * not offer them as a record type, a ranking or a key entry.
 */
export const heldFamilies = (config: { totals: Totals; subtypes: { subtype: string; count: number }[] } | null | undefined): FamilyId[] =>
  MAP_FAMILIES.filter(f => f !== "hoards" || !config || (config.totals.families.hoards || 0) > 0 || config.subtypes.some(s => s.subtype === "coin_hoard" && s.count > 0));

/** Evidence breadth: the sum of log10(1 + n) over map families (how the place list ranks by default). */
export const breadth = (counts: Partial<Record<FamilyId, number>>) =>
  MAP_FAMILIES.reduce((s, f) => s + Math.log10(1 + (counts[f] || 0)), 0);

/** The record type with the most records at a place, which colours its marker and its row. */
export function dominantFamily(counts: Partial<Record<FamilyId, number>>): FamilyId {
  let best: FamilyId = "papyri", n = -1;
  for (const f of RECORD_FAMILIES) if ((counts[f] || 0) > n) { best = f; n = counts[f] || 0; }
  return best;
}
