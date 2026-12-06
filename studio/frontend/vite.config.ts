import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5185,
    proxy: { '/api': `http://127.0.0.1:${process.env.STUDIO_API_PORT || 9350}` },
  },
})
