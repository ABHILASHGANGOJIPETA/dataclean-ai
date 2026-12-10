import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwind()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/node_modules[\\/](?:recharts|victory-vendor|d3-[^\\/]+)[\\/]/.test(id)) return 'charts'
        },
      },
    },
  },
  server: {
    host: '127.0.0.1', strictPort: true,
    proxy: { '/api': {
      target: 'http://127.0.0.1:8501',
      configure(proxy) {
        // Preserve the browser's same-origin Host and Origin for gateway checks.
        proxy.on('proxyReq', (request, incoming) => {
          if (incoming.headers.host) request.setHeader('Host', incoming.headers.host)
        })
      },
    } },
  },
})
