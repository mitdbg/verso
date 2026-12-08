import { sha256 } from "@noble/hashes/sha2.js";

/** Verify the same SHA-256 on HTTP and secure origins; never bypass integrity. */
export async function assetSha256(bytes: Uint8Array): Promise<string> {
  const digest = globalThis.crypto?.subtle
    ? new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", bytes as BufferSource))
    : sha256(bytes);
  return [...digest].map(byte => byte.toString(16).padStart(2, "0")).join("");
}
