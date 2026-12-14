import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const connectionFile = fileURLToPath(new URL('../server/var/connection.json', import.meta.url))
function connection() {
  try { return JSON.parse(readFileSync(connectionFile, 'utf8')) }
  catch { return { url: 'http://127.0.0.1:8765' } }
}

export default defineConfig({
  plugins: [vue()],
  base: './',
  server: {
    host: '127.0.0.1', port: 5173, strictPort: true,
    proxy: {
      '/api': {
        target: connection().url,
        changeOrigin: true,
        configure(proxy) {
          proxy.on('proxyReq', (request) => {
            const current = connection()
            if (current.token) request.setHeader('Authorization', `Bearer ${current.token}`)
          })
        },
      },
    },
  },
  build: { target: 'es2022', chunkSizeWarningLimit: 900 },
})
