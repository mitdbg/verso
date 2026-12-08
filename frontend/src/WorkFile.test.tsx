// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { Facts } from "./Detail";
import { rowName } from "./ProvenanceViews";
import { NumbersSection, RecordSheet, RecordsIndex, identificationFacts } from "./WorkFile";
import type { FileRecord, WorkFile } from "./provenanceWorks";

afterEach(cleanup);
const GENERATION = "okg:provenance:branch:default:gen:20261108T160836499987Z:c57a73530456";

const record = (id: string, kind: string, label: string, more: Partial<FileRecord> = {}): FileRecord => ({
  id, kind, kind_label: label, label, title: "Scène galante", artist: null, catalogued: null, ref: id.split(":")[1], url: null, url_label: null, why: [], facts: [], blocks: [], history: null, notes: [],
  images: [], image_note: null, reading: [],
  cite: { title: "Scène galante", artist: null, source: label, identifier: id.split(":")[1], uri: null, text_of: null }, fields: [{ label: "Titre", value: "Scène galante", lang: "fr" }], ...more });

/** MNR 442 as the export holds it: a notice and a Wikidata item read together, and a Munich card that states the number but is not. */
const NOTICE = record("notice:MNR00442", "notice", "French notice", { ref: "MNR 442", artist: "KNUPFER Nicolaus", url: "https://www.pop.culture.gouv.fr/notice/mnr/MNR00442",
  cite: { title: "Scène galante", artist: "KNUPFER Nicolaus", source: "Ministère de la Culture (France), base Rose-Valland (MNR-Jeu de Paume)", identifier: "MNR 442, notice modifiée le 28 septembre 2026",
    uri: "https://www.pop.culture.gouv.fr/notice/mnr/MNR00442", text_of: "Historique and notes of the notice, as published" },
  history: { kind: "notice", translated: true, paragraphs: [
    { fr: "Le panneau est acheté le 20 novembre 1940 à Paris par Karl Haberstock à Hugo Engel (1).", en: [{ en: "The panel was bought in Paris on 20 November 1940 by Karl Haberstock from Hugo Engel (1)." }] },
    { fr: "Dort als Inventar übernommen. Le panneau est enregistré sous le numéro 4544.", en: [{ fr: "Dort als Inventar übernommen." }, { en: "The panel was recorded under number 4544." }] }] },
  notes: [{ n: "1", text: "MEAE/209SUP323 C47 et 209SUP482 P167." }] });
const WIKIDATA = record("wikidata:Q111644611", "wikidata", "Wikidata", { why: ["Both state MNR 442."] });
const FILE: WorkFile = {
  titles: [{ title: "the party", from: ["Wikidata"] }],
  identification: [{ key: "artist", label: "Artist", values: [{ parts: ["KNUPFER Nicolaus"], lang: "fr", from: ["French notice"] }, { parts: ["Nicolaus Knüpfer", "Nikolaus Knüpfer"], lang: null, from: ["Wikidata"] }] },
    { key: "catalogue", label: "Name in the catalogue", values: [{ parts: ["Engel, [Blank]"], lang: null, from: ["Munich accession card"] }] }],
  numbers: { stated: [
    { kind: "munich", label: "Munich number", norm: "4544", value: "4544", stated: [
      { record: "notice:MNR00442", from: "French notice", verbatim: "4544", how: "extracted", how_words: "read from the notice's text", sentence: "4544 : numéro du Central Collecting Point de Munich." },
      { record: "wikidata:Q111644611", from: "Wikidata", verbatim: "4544", how: "stated", how_words: "stated by the source", sentence: null }] }],
    others: { total: 1, items: [{ id: "card:167410615", kind: "card", title: "The Party", artist: null, catalogued: "Engel, [Blank]", source: { name: "National Archives", ref: "Card 4544/Aussee 3193", url: null }, thumb: null, match: null,
      label: "Munich accession card", shares: ["Munich number 4544"] }] } },
  records: [NOTICE, WIKIDATA], machine_reading: "The National Archives' machine reading of the card. It has errors.",
};

it("gives each record's own words for the object, with the record that writes them, and never calls a card's catalogue name the artist", () => {
  render(<Facts facts={identificationFacts(FILE)} />);
  const artist = screen.getByText("Artist").closest("div")!;
  expect(within(artist).getByText("KNUPFER Nicolaus")).toHaveAttribute("lang", "fr");
  expect(within(artist).getByText("Nicolaus Knüpfer · Nikolaus Knüpfer")).toBeInTheDocument();     // one record's values stay together
  expect(within(artist).getByText("French notice")).toBeInTheDocument();
  expect(within(artist).queryByText("Engel, [Blank]")).toBeNull();
  const catalogue = screen.getByText("Name in the catalogue").closest("div")!;
  expect(within(catalogue).getByText("Engel, [Blank]")).toBeInTheDocument();
  expect(within(catalogue).getByRole("button", { name: "About the name in the catalogue" })).toBeInTheDocument();
  cleanup();
  // A file of one record names no record beside its values.
  render(<Facts facts={identificationFacts({ ...FILE, records: [NOTICE] })} />);
  expect(screen.queryByText("French notice")).toBeNull();
});

it("words a list row's name as a catalogue name where a work is known from a card alone", () => {
  expect(rowName({ artist: "Nicolaus Knupfer", catalogue_name: null })).toBe("Nicolaus Knupfer");
  expect(rowName({ artist: null, catalogue_name: "Engel, [Blank]" })).toBe("catalogued under Engel, [Blank]");
  expect(rowName({ artist: null, catalogue_name: null })).toBeNull();
});

it("lists each number with the record and words that state it, opens the search for it, and names other records that state it", () => {
  const onSearch = vi.fn(), onOpen = vi.fn();
  render(<NumbersSection file={FILE} onSearch={onSearch} onOpen={onOpen} />);
  fireEvent.click(screen.getByRole("button", { name: "4544" }));
  expect(onSearch).toHaveBeenCalledWith("Munich 4544");
  expect(screen.getByText("4544 : numéro du Central Collecting Point de Munich.")).toHaveAttribute("lang", "fr");
  expect(screen.getByText(/read from the notice's text/)).toBeInTheDocument();
  const others = screen.getByRole("list", { name: "Other records that state these numbers" });
  expect(within(others).getByText("Munich accession card · Munich number 4544")).toBeInTheDocument();
  expect(within(others).getByText("catalogued under Engel, [Blank] · Card 4544/Aussee 3193")).toBeInTheDocument();
  fireEvent.click(within(others).getByText("The Party"));
  expect(onOpen).toHaveBeenCalledWith("card:167410615");
});

it("shows a notice's history in its own paragraphs, the French as published first and the machine English under it, with its notes", () => {
  render(<RecordSheet r={NOTICE} main generation={GENERATION} machineNote="" />);
  const section = screen.getByRole("region", { name: /French notice/ });
  const paragraphs = section.querySelectorAll(".at-para");
  expect(paragraphs).toHaveLength(2);
  const [published, aid] = paragraphs[0].querySelectorAll("p");
  expect(published).toHaveAttribute("lang", "fr");
  expect(published).toHaveTextContent("Le panneau est acheté le 20 novembre 1940 à Paris par Karl Haberstock à Hugo Engel (1).");
  expect(aid).toHaveTextContent("The panel was bought in Paris on 20 November 1940 by Karl Haberstock from Hugo Engel (1).");
  // Text with no stored English stays in French, in place, in the English paragraph.
  expect(paragraphs[1].querySelector(".at-para-aid [lang='fr']")).toHaveTextContent("Dort als Inventar übernommen.");
  expect(within(section).getByText("MEAE/209SUP323 C47 et 209SUP482 P167.")).toBeInTheDocument();
  expect(within(section).getByRole("link", { name: /Notice on POP/ })).toHaveAttribute("href", "https://www.pop.culture.gouv.fr/notice/mnr/MNR00442");
  // The page writes nothing of its own about the people a record names.
  expect(section).not.toHaveTextContent(/ALIU|report/i);
});

it("copies a citation that names the artist and the holder, and text that says whose words it is", () => {
  const copied: string[] = [];
  Object.assign(navigator, { clipboard: { writeText: (text: string) => { copied.push(text); return Promise.resolve(); } } });
  render(<RecordSheet r={NOTICE} main generation={GENERATION} machineNote="" />);
  fireEvent.click(screen.getByRole("button", { name: /Copy citation/ }));
  fireEvent.click(screen.getByRole("button", { name: /Copy text/ }));
  expect(copied[0]).toBe("Scène galante. KNUPFER Nicolaus. Ministère de la Culture (France), base Rose-Valland (MNR-Jeu de Paume). MNR 442, notice modifiée le 28 septembre 2026. "
    + "https://www.pop.culture.gouv.fr/notice/mnr/MNR00442. Verso graph, version of 8 Nov 2026.");
  expect(copied[1].split("\n")[0]).toBe("Ministère de la Culture (France), base Rose-Valland (MNR-Jeu de Paume), MNR 442, notice modifiée le 28 septembre 2026. Historique and notes of the notice, as published.");
  expect(copied[1]).toContain("Le panneau est acheté le 20 novembre 1940");
  expect(copied[1]).toContain("(1) MEAE/209SUP323 C47 et 209SUP482 P167.");
});

it("shows a museum's history line by line as published and says its notes are not held", () => {
  const museum = record("museum:nga:83", "museum", "National Gallery of Art", { ref: "1937.1.76",
    history: { kind: "museum", lang: null, note_marks: [1, 2], lines: ["Michael M. Zachary [d. 1837], London;[1]", "(sale, Phillips, London, 14-15 April 1826, 1st day, no. 64, bought in);", "gift 1937 to NGA.[2]"] } });
  render(<RecordSheet r={museum} main generation="g" machineNote="" />);
  const lines = screen.getByRole("region", { name: /National Gallery of Art/ }).querySelectorAll(".at-lines li");
  expect([...lines].map(li => li.textContent)).toEqual(["Michael M. Zachary [d. 1837], London;[1]", "(sale, Phillips, London, 14-15 April 1826, 1st day, no. 64, bought in);", "gift 1937 to NGA.[2]"]);
  expect(screen.getByText("The museum’s notes [1] to [2] are not in this data.")).toBeInTheDocument();
});

it("shows a card's scans and its machine reading line by line, and opens the scans large with the reading under each", () => {
  const card = record("card:167383990", "card", "Munich accession card", { ref: "1406/Aussee 1205", catalogued: "Nicolas, Etienne", url: "https://catalog.archives.gov/id/167383990",
    images: [1, 2].map(n => ({ url: `https://catalog.archives.gov/m1946-roll-164-049${n - 1}.jpg`, rights: "The catalogue entry read gives no use restriction.", source: "National Archives", caption: `Card 1406/Aussee 1205, image ${n} of 2` })),
    reading: [{ image: 1, text: "Subject:\nTitus\nPresumed Owner:\nFrance" }, { image: 2, text: "Arrival Date\n28.6.45\nHistory and Ownership:\nEremitage, Leningrad" }] });
  render(<RecordSheet r={card} main={false} generation="g" machineNote="The National Archives' machine reading of the card. It has errors." />);
  const section = screen.getByRole("region", { name: /Munich accession card/ });
  expect(section.querySelectorAll("img")).toHaveLength(2);
  // Not the main record: its own line gives the catalogue's name as a catalogue name.
  expect(within(section).getByText("Scène galante · catalogued under Nicolas, Etienne")).toBeInTheDocument();
  const readings = section.querySelectorAll("pre.at-cardread");
  expect(readings).toHaveLength(2);
  expect(readings[1].textContent).toBe("Arrival Date\n28.6.45\nHistory and Ownership:\nEremitage, Leningrad");     // every line, as the reading gives it
  fireEvent.click(screen.getByRole("button", { name: "Open the 2 images side by side, with the reading" }));
  const viewer = screen.getByRole("dialog", { name: "Images: Munich accession card 1406/Aussee 1205" });
  expect(viewer.parentElement).toBe(document.body);                    // above the page, so the phone's header cannot cover its Close button
  expect(within(viewer).getAllByRole("group", { name: "Machine reading by the National Archives" })).toHaveLength(2);
  expect(within(viewer).getByText(/History and Ownership:/)).toBeInTheDocument();
  fireEvent.click(within(viewer).getByRole("button", { name: "Close the images" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("does not show again a picture the page already shows, and lists the records of a file of three or more", () => {
  const museum = record("museum:nga:83", "museum", "National Gallery of Art", { images: [{ file: "abc.jpg", rights: "CC0", source: "National Gallery of Art", caption: "Lucretia" }] });
  render(<RecordSheet r={museum} main generation="g" machineNote="" pictureFile="abc.jpg" />);
  expect(document.querySelector("img")).toBeNull();
  cleanup();
  render(<RecordsIndex file={FILE} />);
  expect(screen.queryByText(/Records in this file/)).toBeNull();
  cleanup();
  render(<RecordsIndex file={{ ...FILE, records: [NOTICE, WIKIDATA, record("card:1", "card", "Munich accession card")] }} />);
  expect(screen.getByText("Records in this file · 3")).toBeInTheDocument();
});
