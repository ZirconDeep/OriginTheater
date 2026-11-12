import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const port = process.env.ORIGINTHEATER_PORT || '8765'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': `http://127.0.0.1:${port}`,
    },
  },
})
