import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// There is no dev server: Vite's proxy hides backend stream failures (see spikes/01-streaming).
// FastAPI serves dist/ from the same origin; use `npm run watch` while developing.
export default defineConfig({
  plugins: [react()],
  build: { chunkSizeWarningLimit: 4000 },
});
