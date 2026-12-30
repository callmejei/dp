import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // Fonts stay as files: the content security policy does not allow data: fonts.
  build: { assetsInlineLimit: 0 },
  // `npm run dev` uses the Docker stack for everything except the UI files.
  server: {
    proxy: Object.fromEntries(
      ["/api", "/hub", "/_cml"].map((p) => [p, { target: "http://hub-ui.localhost:8090", changeOrigin: true }]),
    ),
  },
});
