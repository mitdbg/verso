/** Single-KB routing constants for standalone Verso. */
export type KbId = "provenance";
export interface Kb { id: KbId; title: string; home: string }

export const KBS: readonly Kb[] = [
  { id: "provenance", title: "Art provenance", home: "/provenance" },
];
export const DEFAULT_KB: KbId = "provenance";
export const kbById = () => KBS[0]!;
export const kbOfPath = (): KbId => "provenance";

/** Height of the compact phone header, in the stylesheet as --header-h. */
export const HEADER_PHONE = 112;
