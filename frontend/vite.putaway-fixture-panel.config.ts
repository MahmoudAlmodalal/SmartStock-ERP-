import path from "node:path";
import { fileURLToPath } from "node:url";
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

const output = process.env.PUTAWAY_FIXTURE_PANEL_OUT;
if (!output || !path.isAbsolute(output) || path.basename(output) !== "putaway-fixture-panel") {
  throw new Error("Dedicated fixture-panel output directory required.");
}
export default defineConfig({
  plugins: [vue()],
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  publicDir: false,
  build: {
    outDir: output,
    emptyOutDir: false,
    lib: {
      entry: fileURLToPath(new URL("./e2e/putaway-fixture-panel.ts", import.meta.url)),
      name: "SmartStockPutawayFixturePanel",
      formats: ["iife"],
      fileName: () => "putaway-fixture-panel.js",
    },
  },
});
