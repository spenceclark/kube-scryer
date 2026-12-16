import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// There is no dev server: Vite's proxy hides backend stream failures (see spikes/01-streaming).
// FastAPI serves the build from the same origin, and it ships inside the Python package.
// Use `npm run watch` while developing.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../server/src/kubescryer/web",
    emptyOutDir: true,
    license: { fileName: "licenses.md" },
    chunkSizeWarningLimit: 4000,
  },
});
