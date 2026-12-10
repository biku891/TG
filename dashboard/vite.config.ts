import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:7788',
        changeOrigin: true,
      },
      '/stream': {
        target: 'http://localhost:7788',
        changeOrigin: true,
        headers: { 'Connection': 'keep-alive' },
      },
      '/health': {
        target: 'http://localhost:7788',
        changeOrigin: true,
      },
      '/metrics': {
        target: 'http://localhost:7788',
        changeOrigin: true,
      },
    },
  },
})
