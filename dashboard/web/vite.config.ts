import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Built into dist/ and served by dashboard/app.py (FastAPI). Dev: `npm run dev` proxies /api to :8765.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "/",
  server: { port: 5174, strictPort: true, proxy: { "/api": "http://127.0.0.1:8765" } },
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false, chunkSizeWarningLimit: 1800, target: "es2022" },
  test: { environment: "jsdom", include: ["src/**/*.test.ts", "src/**/*.test.tsx"] },
} as never);
