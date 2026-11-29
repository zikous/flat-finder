import { defineConfig } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";

// The built app is written straight into the Python package, where FastAPI serves it.
export default defineConfig({
  plugins: [svelte()],
  build: { outDir: "../flat_finder/static", emptyOutDir: true },
  server: { proxy: { "/api": "http://127.0.0.1:8765" } },
});
