import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { execSync } from "node:child_process";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { brotliCompressSync, constants as zlib } from "node:zlib";
import type { Plugin } from "vite";

/** Build id shown in Verso's Sources page: git short sha or env override. */
function buildId(): string {
  if (process.env.VERSO_BUILD_ID || process.env.ATLAS_BUILD_ID) {
    return (process.env.VERSO_BUILD_ID || process.env.ATLAS_BUILD_ID)!;
  }
  try {
    return execSync("git describe --always --dirty --abbrev=7", { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
  } catch {
    return "dev";
  }
}

/**
 * Brotli copies of the built scripts and stylesheets (`<file>.br`), which the
 * Verso backend sends to browsers that accept Brotli encoding.
 */
function precompress(): Plugin {
  let outDir = "dist";
  return {
    name: "verso-precompress",
    apply: "build",
    configResolved(config) {
      outDir = config.build.outDir;
    },
    closeBundle() {
      const dir = new URL(`./${outDir}/assets/`, import.meta.url);
      for (const name of readdirSync(dir)) {
        if (!/\.(js|css)$/.test(name)) continue;
        const body = readFileSync(new URL(name, dir));
        writeFileSync(
          new URL(`${name}.br`, dir),
          brotliCompressSync(body, {
            params: { [zlib.BROTLI_PARAM_QUALITY]: 11, [zlib.BROTLI_PARAM_SIZE_HINT]: body.length },
          }),
        );
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), precompress()],
  define: { __BUILD_ID__: JSON.stringify(buildId()) },
  server: {
    host: "127.0.0.1",
    port: Number(process.env.VERSO_WEB_PORT || process.env.ATLAS_WEB_PORT || 4173),
    strictPort: true,
    proxy: {
      "/api/atlas": { target: process.env.VERSO_API_URL || process.env.ATLAS_API_URL || "http://127.0.0.1:4174" },
    },
  },
});
