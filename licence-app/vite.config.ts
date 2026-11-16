import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  base: "./",
  clearScreen: false,
  server: { port: 1421, strictPort: true },
  build: { target: "es2020", outDir: "dist" },
});
