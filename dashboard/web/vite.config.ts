import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Built into dist/ and served by dashboard/app.py (FastAPI). Dev: `npm run dev` proxies /api to :8765.
// Override with FB_API (backend URL) and FB_PORT (dev-server port), e.g. FB_API=http://127.0.0.1:8766 FB_PORT=5175.
const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
const API = env.FB_API ?? "http://127.0.0.1:8765";
const PORT = Number(env.FB_PORT ?? 5174);

export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "/",
  server: { port: PORT, strictPort: true, proxy: { "/api": { target: API, changeOrigin: false, ws: false } } },
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false, chunkSizeWarningLimit: 1800, target: "es2022" },
  test: { environment: "jsdom", include: ["src/**/*.test.ts", "src/**/*.test.tsx"] },
} as never);
