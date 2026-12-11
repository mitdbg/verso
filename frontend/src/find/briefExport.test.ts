import { describe, expect, it } from "vitest";
import {
  briefBaseFilename,
  briefThumbSrc,
  briefYearSpan,
  buildBriefBibtex,
  buildBriefJsonLd,
  buildBriefMarkdown,
  type ExportableBrief,
} from "./briefExport";

const SAMPLE_BRIEF: ExportableBrief = {
  name: "Haberstock 1941 Paris Transfers",
  description: "Working provenance dossier covering occupied Paris acquisitions.",
  author: "Dr. Elena Rostova",
  slug: "haberstock-1941",
  permalink: "https://verso.example.org/provenance/brief/haberstock-1941",
  updated_at: "2026-12-11T04:00:00Z",
  items: [
    {
      id: "notice:MNR00380",
      title: "Portrait of a Lady",
      artist: "Jean-Baptiste Greuze",
      kind: "notice",
      kind_label: "French MNR notice",
      place: "Paris, France",
      first: 1941,
      last: 1945,
      picture: "mnr380.jpg",
      source: {
        name: "Base Rose-Valland (MNR-Jeu de Paume)",
        ref: "MNR 380",
        url: "https://pop.culture.gouv.fr/notice/mnr/MNR00380",
        licence: "Licence Ouverte 2.0",
      },
      note: "Sold in Paris in 1941; recovered at Munich CCP.",
    },
    {
      id: "aic_open:12345",
      title: "Still Life & Flowers",
      artist: "Rachel Ruysch",
      kind: "aic_open",
      kind_label: "Art Institute of Chicago",
      image_url: "https://www.artic.edu/iiif/2/abc/full/600,/0/default.jpg",
      source: {
        name: "Art Institute of Chicago Open Data",
        ref: "1942.55",
        url: "https://www.artic.edu/artworks/12345",
        licence: "CC0 1.0 Public Domain",
      },
      note: "Check 1933–1942 ownership gap.",
    },
  ],
};

describe("briefExport", () => {
  it("resolves local and proxied external CC0 thumbnails cleanly", () => {
    expect(briefThumbSrc({ picture: "mnr380.jpg" })).toBe("/api/atlas/provenance/images/mnr380.jpg");
    expect(briefThumbSrc({ image_url: "https://www.artic.edu/iiif/2/abc/full/600,/0/default.jpg" })).toBe(
      "/api/atlas/provenance/ext-image?url=https%3A%2F%2Fwww.artic.edu%2Fiiif%2F2%2Fabc%2Ffull%2F600%2C%2F0%2Fdefault.jpg",
    );
    expect(briefThumbSrc({ image_url: "http://insecure.example/x.jpg" })).toBeNull();
  });

  it("formats year spans and base filenames", () => {
    expect(briefYearSpan(1941, 1945)).toBe("1941–1945");
    expect(briefYearSpan(1941, 1941)).toBe("1941");
    expect(briefYearSpan(null, null)).toBe("");
    expect(briefBaseFilename({ slug: "haberstock-1941", name: "Ignored" })).toBe("verso-brief-haberstock-1941");
    expect(briefBaseFilename({ name: "Haberstock 1941 Paris!" })).toBe("verso-case-haberstock-1941-paris");
  });

  it("builds citation-complete Markdown", () => {
    const md = buildBriefMarkdown(SAMPLE_BRIEF, "https://verso.example.org");
    expect(md).toContain("# Haberstock 1941 Paris Transfers");
    expect(md).toContain("Dr. Elena Rostova");
    expect(md).toContain("Base Rose-Valland (MNR-Jeu de Paume) (MNR 380)");
    expect(md).toContain("https://verso.example.org/provenance/file/notice:MNR00380");
    expect(md).toContain("Sold in Paris in 1941; recovered at Munich CCP.");
  });

  it("builds valid Schema.org / Linked Art JSON-LD", () => {
    const parsed = JSON.parse(buildBriefJsonLd(SAMPLE_BRIEF, "https://verso.example.org"));
    expect(parsed["@type"]).toBe("Collection");
    expect(parsed.numberOfItems).toBe(2);
    expect(parsed.hasPart[0].identifier).toBe("notice:MNR00380");
    expect(parsed.hasPart[0].holdingArchive.name).toBe("Base Rose-Valland (MNR-Jeu de Paume)");
    expect(parsed.hasPart[0].temporalCoverage).toBe("1941–1945");
    expect(parsed.hasPart[1].license).toBe("CC0 1.0 Public Domain");
  });

  it("builds properly escaped BibTeX entries", () => {
    const bib = buildBriefBibtex(SAMPLE_BRIEF, "https://verso.example.org");
    expect(bib).toContain("@misc{verso_notice_mnr00380,");
    expect(bib).toContain("@misc{verso_aic_open_12345,");
    expect(bib).toContain("title = {Still Life \\& Flowers}");
    expect(bib).toContain("year = {1941}");
    expect(bib).toContain("url = {https://pop.culture.gouv.fr/notice/mnr/MNR00380}");
  });
});
