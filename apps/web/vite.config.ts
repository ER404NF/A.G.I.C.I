import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Where /api/v1 is proxied in development. The container stack sets API_PROXY_TARGET to the api service;
// natively it is the local API. Read here only: it never reaches the browser bundle.
const apiTarget = process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Said out loud, not left to the default: a source map would publish paths of the build computer.
  build: { sourcemap: false },
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    // M1.24.2: web:5173, api:8000 (local dev only — proxies /api/v1
    // to the backend so the frontend never needs a hardcoded origin).
    // `host: '127.0.0.1'` is explicit rather than left to Vite's own
    // default — found, by actually testing this, that Vite's default
    // binds IPv6-only loopback (`[::1]`) in this environment, which
    // Playwright's own webServer readiness check (and a plain `curl
    // 127.0.0.1:5173`) cannot reach at all.
    // `ws: true` so the system WebSocket (WS /api/v1/ws/system, M1.14)
    // is proxied too, not just plain HTTP.
    proxy: {
      '/api/v1': { target: apiTarget, ws: true },
    },
  },
})
