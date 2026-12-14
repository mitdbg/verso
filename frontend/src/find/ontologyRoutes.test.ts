import { describe, expect, it } from "vitest";
import { collectionId, entityParams, pageOf, saleId } from "./placesModel";
import { citedRows } from "./askModel";

describe("ontology dossier routing", () => {
  it("routes collections, sales, and entity dossiers", () => {
    expect(pageOf("/provenance/collections")).toBe("collections");
    expect(pageOf("/provenance/collection/rothschild-collection")).toBe("collection");
    expect(collectionId("/provenance/collection/rothschild-collection")).toBe("rothschild-collection");

    expect(pageOf("/provenance/sales")).toBe("sales");
    expect(pageOf("/provenance/sale/D-1234")).toBe("sale");
    expect(saleId("/provenance/sale/D-1234")).toBe("D-1234");

    expect(pageOf("/provenance/entity/person/rembrandt-van-rijn")).toBe("entity");
    expect(entityParams("/provenance/entity/person/rembrandt-van-rijn")).toEqual({
      type: "person",
      id: "rembrandt-van-rijn",
    });
    expect(entityParams("/provenance/entity/organization/paul-graupe")).toEqual({
      type: "organization",
      id: "paul-graupe",
    });
    expect(entityParams("/provenance/entity/other/foo")).toBeNull();
  });

  it("links Ask citations to collection, sale, and entity dossiers", () => {
    const rows = citedRows(
      ["collection:rothschild-collection", "sale_event:D-1234", "person:rembrandt-van-rijn", "org:paul-graupe"],
      {
        "collection:rothschild-collection": { collection: "rothschild-collection", title: "Rothschild Collection", artist: "", kind: "collection" },
        "sale_event:D-1234": { sale: "D-1234", title: "Graupe Sale 142", artist: "Paul Graupe", kind: "sale_event" },
        "person:rembrandt-van-rijn": { entity: { type: "person", id: "rembrandt-van-rijn" }, title: "Rembrandt van Rijn", artist: "", kind: "person" },
        "org:paul-graupe": { entity: { type: "organization", id: "paul-graupe" }, title: "Paul Graupe", artist: "", kind: "organization" },
      },
    );
    expect(rows.map(r => r.href)).toEqual([
      "/provenance/collection/rothschild-collection",
      "/provenance/sale/D-1234",
      "/provenance/entity/person/rembrandt-van-rijn",
      "/provenance/entity/organization/paul-graupe",
    ]);
  });
});
