import type { FamilyId } from "./api";

/**
 * One hue per record type, used in counts, the timeline, lists, cluster rings, the key and the map.
 *
 * Every pair of the eight map types stays apart for readers with protan, deutan or tritan colour
 * vision (OKLab distance of at least 8 under each simulation, 15 with full colour vision), and each
 * has 3:1 contrast on the panel's paper; palette.test.ts checks both. The earlier set drew papyri
 * and isotope specimens in two ochres a protan or deutan reader could not tell apart. Colour is never
 * the only channel: a row names its type, the key names every colour.
 */
export const FAMILY_COLORS: Record<FamilyId, string> = {
  papyri: "#ad8604",        // ochre
  inscriptions: "#3947a1",  // lapis
  objects: "#9f407d",       // murex
  finds: "#219ea4",         // verdigris
  specimens: "#d66e77",     // coral
  samples: "#417841",       // leaf
  texts: "#833a08",         // terracotta
  hoards: "#897bde",        // violet
  coins: "#5f51b0",         // the hoards' hue, darker; always drawn with its name
  other: "#6d7a72",
};
/** Culture-attributed objects: hollow rings in the objects' hue, a secondary layer. */
export const ATTRIBUTED_COLOR = FAMILY_COLORS.objects;
