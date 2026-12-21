import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  build: { rollupOptions: { output: { manualChunks: { charts: ['recharts'], xlsx: ['xlsx'], vendor: ['react', 'react-dom', '@tanstack/react-query'] } } } },
  server: { port: 5173, strictPort: true, proxy: { '/api': 'http://127.0.0.1:8001' } },
});
