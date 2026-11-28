import { rmSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { defineConfig } from "vite";

const adminRoot = fileURLToPath(new URL(".", import.meta.url));
const assetsDir = fileURLToPath(new URL("./assets", import.meta.url));

export default defineConfig({
  root: fileURLToPath(new URL("./src", import.meta.url)),
  base: "./",
  plugins: [{
    name: "clean-compiled-assets",
    buildStart() {
      rmSync(assetsDir, { recursive: true, force: true });
    },
  }],
  build: {
    outDir: adminRoot,
    emptyOutDir: false,
    assetsDir: "assets",
    target: "es2022",
  },
});
