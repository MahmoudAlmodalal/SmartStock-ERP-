/// <reference types="vitest/config" />
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

// The app is served by Frappe under /smartstock on the tenant origin.
// In development, /api is proxied to the mock server (npm run mock) or a real site.
export default defineConfig(({ command }) => ({
  // Production assets are served from the Frappe app's public folder.
  base: command === "build" ? "/assets/smartstock/frontend/" : "/smartstock/",
  plugins: [vue()],
  build: {
    outDir: "../smartstock/public/frontend",
    emptyOutDir: true,
    rollupOptions: {
      // Fixed names let smartstock/www/smartstock.html reference the build without a manifest.
      output: {
        entryFileNames: "app.js",
        chunkFileNames: "[name].js",
        assetFileNames: "app[extname]",
      },
    },
  },
  server: {
    proxy: { "/api": process.env.SMARTSTOCK_API ?? "http://127.0.0.1:8787" },
  },
  test: { environment: "jsdom" },
}));
