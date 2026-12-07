/// <reference types="vitest/config" />
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

// The app is served by Frappe under /smartstock on the tenant origin.
// In development, /api is proxied to the mock server (npm run mock) or a real site.
export default defineConfig({
  base: "/smartstock/",
  plugins: [vue()],
  server: {
    proxy: { "/api": process.env.SMARTSTOCK_API ?? "http://127.0.0.1:8787" },
  },
  test: { environment: "jsdom" },
});
