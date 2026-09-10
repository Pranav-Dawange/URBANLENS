import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // Proxy /api/* → http://localhost:8000/* during development.
    // This avoids CORS preflight entirely in the browser.
    // Note: the apiClient in src/api/api.ts uses VITE_API_BASE_URL directly
    // (http://localhost:8000) so axios calls go through CORS which is already
    // enabled on the FastAPI backend. The proxy here is an optional safety net.
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
