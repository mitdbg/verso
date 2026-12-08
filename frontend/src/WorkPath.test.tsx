// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { PathSection, pathMarks, stepRoles } from "./WorkPath";
import type { FileRecord, MapPlaceInfo, StopRow, WorkStop } from "./provenanceWorks";

afterEach(cleanup);

const place = (id: string, name: string, lat: number, lon: number, kind = "town"): MapPlaceInfo => ({ id, name, lat, lon, kind, country: "FR" });
const row = (more: Partial<StopRow>): StopRow => ({ record_id: "notice:MNR00442", layer: "owner", status: "placed", place_id: null, written: null, words: null, field: "Historique", how: "text", lang: "fr",
  date_words: null, date_how: "stated", ...more });
const stop = (n: number | null, at: MapPlaceInfo | null, rows: StopRow[], more: Partial<WorkStop> = {}): WorkStop => ({ n, place: at, also: [], now: false, paper: null, rows, ...more });
const record = (id: string, label: string, ref: string): FileRecord => ({ id, kind: id.split(":")[0], kind_label: label, label, title: "Scène galante", artist: null, catalogued: null, ref, url: null, url_label: null, why: [],
  facts: [], blocks: [], history: null, notes: [], images: [], image_note: null, reading: [], cite: { title: "Scène galante", artist: null, source: label, identifier: ref, uri: null, text_of: null }, fields: [] });

const PARIS = place("paris", "Paris", 48.857, 2.352), LOUVRE = place("louvre", "Louvre, Paris", 48.861, 2.336, "museum"), MUNICH = place("ccp-munich", "Munich Central Collecting Point", 48.146, 11.568, "collecting"),
  MACON = place("fr-macon", "Mâcon", 46.307, 4.832), AUSSEE = place("aussee", "Alt Aussee", 47.64, 13.78, "depot");
const BOUGHT = "Le panneau est acheté le 20 novembre 1940 à Paris par Karl Haberstock à Hugo Engel (1) et revendu 5 500 RM le 6 janvier 1941 au musée de Linz (numéro 1607) (2).";
const GIVEN = "Le panneau est attribué au musée du Louvre (département des Peintures) par l'Office des Biens et Intérêts Privés en 1950, puis déposé au musée des Ursulines de Mâcon par arrêté du ministère de l’Éducation nationale du 8 avril 1954 (A. 892) (3).";
const NOTICE = record("notice:MNR00442", "French notice", "MNR 442"), CARD = record("card:167410615", "Munich accession card", "4544/Aussee 3193");

/** MNR 442 as the export's stops hold it: the notice's four places, the last two named by one sentence. */
const STOPS: WorkStop[] = [
  stop(1, PARIS, [row({ place_id: "paris", written: "Paris", words: BOUGHT, date_words: "1940" })]),
  stop(2, MUNICH, [row({ layer: "depot", place_id: "ccp-munich", written: "Central Collecting Point de Munich", words: "Le panneau est enregistré au Central Collecting Point de Munich sous le numéro 4544.", date_how: "place", date_words: "No date in this sentence. The place worked 1945 to 1951" })]),
  stop(3, LOUVRE, [row({ place_id: "louvre", written: "musée du Louvre", words: GIVEN, date_words: "1950" })], { paper: "attribué" }),
  stop(4, MACON, [row({ place_id: "fr-macon", written: "Mâcon", words: GIVEN, date_words: "1950" }),
    row({ layer: "museum", place_id: "fr-macon", written: "Mâcon", words: "musée des Ursulines ; Bourgogne-Franche-Comté ; Saône-et-Loire ; Mâcon", field: "Localisation", how: "field", date_how: "now", date_words: "Held now" })], { now: true }),
];

it("says what kind of statement puts the work at a step, and nothing for a place read from an ownership text", () => {
  expect(stepRoles(STOPS[0])).toEqual([]);
  expect(stepRoles(STOPS[1])).toEqual(["collecting point"]);
  expect(stepRoles(STOPS[2])).toEqual(["on paper only: “attribué”"]);
  expect(stepRoles(STOPS[3])).toEqual(["held now"]);
  expect(stepRoles(stop(1, AUSSEE, [row({ record_id: CARD.id, layer: "depot", field: "Depot", how: "field", words: "Depot: Aussee" })]))).toEqual(["depot"]);
  expect(stepRoles(stop(3, PARIS, [row({ record_id: CARD.id, layer: "exit", field: "Exit", how: "machine", words: "Exit 18.4.46 to Paris" })]))).toEqual(["sent here from the collecting point"]);
});

it("lists the steps in order with the record’s own words and never prints a year read from a sentence", () => {
  const onPlace = vi.fn();
  const { container } = render(<PathSection stops={STOPS} differences={[]} records={[NOTICE]} onPlace={onPlace} />);
  const steps = [...container.querySelectorAll(".at-path > li")];
  expect(steps.map(li => li.querySelector(".at-path-no")?.textContent)).toEqual(["1", "2", "3", "4"]);
  expect(steps[0].querySelector("q")).toHaveTextContent(BOUGHT);
  expect(steps[0].querySelector("q strong")).toHaveTextContent("Paris");
  // The export dates Mâcon 1950; the notice says 8 April 1954. No year stands apart from the sentence.
  expect([...container.querySelectorAll(".at-path-where")].map(w => w.textContent).join("|")).not.toMatch(/19\d\d/);
  expect(steps[1]).toHaveTextContent("No date in this sentence.");
  fireEvent.click(screen.getByRole("button", { name: "Mâcon" }));
  expect(onPlace).toHaveBeenCalledWith("fr-macon");
});

it("cuts a sentence an earlier step showed in full to the words around this step’s place, and marks the cuts", () => {
  const { container } = render(<PathSection stops={STOPS} differences={[]} records={[NOTICE]} onPlace={() => {}} />);
  const steps = [...container.querySelectorAll(".at-path > li")];
  expect(steps[2].querySelector("q")?.textContent).toBe(GIVEN);
  const again = steps[3].querySelector("q")?.textContent || "";
  expect(again.startsWith("… ")).toBe(true);
  expect(again).toContain("déposé au musée des Ursulines de Mâcon par arrêté");
  expect(again.length).toBeLessThan(GIVEN.length);
  // Every word shown is the record's, in the record's order.
  expect(GIVEN).toContain(again.replace(/^… /, "").replace(/ …$/, ""));
});

it("names a single record once above the steps, and each record beside its words when there are several", () => {
  const one = render(<PathSection stops={STOPS} differences={[]} records={[NOTICE]} onPlace={() => {}} />);
  expect(one.container.querySelector(".at-path-lead")).toHaveTextContent("Every step is from French notice MNR 442.");
  expect(one.container.querySelectorAll(".at-path-row .at-from button")).toHaveLength(0);
  cleanup();
  const card = row({ record_id: CARD.id, layer: "depot", place_id: "ccp-munich", field: "Series", how: "series", words: "Series: Munich accession cards", date_how: "machine", date_words: "Arrival 17.7.45, exit 1946" });
  const two = render(<PathSection stops={[STOPS[0], stop(2, MUNICH, [card, STOPS[1].rows[0]])]} differences={[]} records={[NOTICE, CARD]} onPlace={() => {}} />);
  const munich = two.container.querySelectorAll(".at-path > li")[1];
  expect(munich).toHaveTextContent("Arrival 17.7.45, exit 1946");
  expect(munich).toHaveTextContent("Munich accession card 4544/Aussee 3193 · dates from the machine reading of the card");
  expect(munich).toHaveTextContent("French notice MNR 442");
  expect(munich.querySelectorAll(".at-from button.at-path-source")).toHaveLength(2);
});

it("leaves a sentence that names no place out of the path, and keeps a place the map cannot draw", () => {
  const argued = stop(null, null, [row({ status: "none", words: "Son petit-fils, également prénommé Edmond, né en 1926, était âgé de 14 ans seulement en 1940." })]);
  const country = stop(null, null, [row({ record_id: CARD.id, layer: "exit", status: "broad", written: "France", words: "Exit 3-6.49 to France", field: "Exit", how: "machine" })]);
  const { container } = render(<PathSection stops={[argued, STOPS[0], country]} differences={[]} records={[NOTICE, CARD]} onPlace={() => {}} />);
  expect(container.textContent).not.toContain("petit-fils");
  const steps = [...container.querySelectorAll(".at-path > li")];
  expect(steps).toHaveLength(2);
  expect(steps[1]).toHaveClass("is-unplaced");
  expect(steps[1]).toHaveTextContent("France");
  expect(steps[1]).toHaveTextContent("as written; not on the map");
});

it("says where a check found the records differ, in the check’s own sentence", () => {
  const said = "The notice reads Munich number 1758. Wikidata states 769 for the same MNR record.";
  const { container } = render(<PathSection stops={STOPS} differences={[{ id: "number-MNR00234", check: "mnr-number-agrees", name: "Munich number on French notices", summary: said }]} records={[NOTICE]} onPlace={() => {}} />);
  expect(container.querySelector(".at-differs li")).toHaveTextContent(`The records differ. ${said}`);
  cleanup();
  expect(render(<PathSection stops={[]} differences={[]} records={[NOTICE]} onPlace={() => {}} />).container).toBeEmptyDOMElement();
});

it("draws one map mark per place with the numbers of the steps there", () => {
  expect(pathMarks(STOPS).map(m => [m.id, m.no])).toEqual([["paris", "1·3"], ["ccp-munich", "2"], ["fr-macon", "4"]]);
  const back = [...STOPS, stop(5, PARIS, [row({ place_id: "paris", written: "Paris", words: "Exit 18.4.46 to Paris" })])];
  expect(pathMarks(back)[0].no).toBe("1+");
  expect(pathMarks([stop(null, null, [row({ written: "France" })])])).toEqual([]);
});

it("shows a sentence once in a step whose rows share it", () => {
  const twice = stop(1, PARIS, [row({ place_id: "paris", written: "Paris", words: BOUGHT }), row({ place_id: "paris", written: "Paris", words: BOUGHT })]);
  const { container } = render(<PathSection stops={[twice]} differences={[]} records={[NOTICE]} onPlace={() => {}} />);
  expect(container.querySelectorAll(".at-path > li q")).toHaveLength(1);
  expect(pathMarks([...STOPS, stop(5, PARIS, [row({ place_id: "paris", written: "Paris", words: "Exit 18.4.46 to Paris" })])])[0].steps).toEqual([1, 3, 5]);
});
