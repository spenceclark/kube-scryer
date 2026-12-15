import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // One page: the component test harness. The chat wiring was proven in spikes 1-3.
  build: { rollupOptions: { input: { harness: "harness.html" } } },
  server: {
    host: "127.0.0.1",
    port: 5175,
    fs: { allow: ["..", "../../../design", "../../../assets"] },
  },
});
