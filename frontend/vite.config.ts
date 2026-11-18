import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// In development the Vite server proxies the API, so the browser sees one origin:
// cookies just work and no CORS configuration is needed. Production uses nginx the same way.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // The code editor is large but only loaded on the practice-room page (lazy route).
    chunkSizeWarningLimit: 6000,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
      '/ws': { target: 'ws://localhost:8000', ws: true },
    },
  },
})
