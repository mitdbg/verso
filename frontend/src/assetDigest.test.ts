import { afterEach, expect, it, vi } from "vitest";
import { assetSha256 } from "./assetDigest";
afterEach(() => vi.unstubAllGlobals());
it("retains SHA-256 integrity on HTTP without WebCrypto", async () => {
  vi.stubGlobal("crypto", {});
  expect(await assetSha256(new TextEncoder().encode("abc"))).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  expect(await assetSha256(new Uint8Array())).toBe("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
  expect(await assetSha256(new TextEncoder().encode("abd"))).not.toBe(await assetSha256(new TextEncoder().encode("abc")));
});
it("does not hide a native cryptographic failure", async () => {
  vi.stubGlobal("crypto", { subtle: { digest: () => Promise.reject(new Error("native failure")) } });
  await expect(assetSha256(new Uint8Array())).rejects.toThrow("native failure");
});
