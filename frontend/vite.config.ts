// frontend/vite.config.ts
import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5178, 
    host: '127.0.0.1', 
    allowedHosts: ['localhost', '127.0.0.1'],
    proxy: {
      '/api': {
        // Если есть переменная API_URL (на проде), берем её. Иначе (на локалке) стучимся в localhost
        target: 'http://127.0.0.1:8787', 
        changeOrigin: true
      }
    }
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url))
    }
  }
})