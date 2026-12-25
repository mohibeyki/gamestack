import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: Object.fromEntries(['/api', '/mcp', '/oauth', '/.well-known'].map((path) => [path, 'http://127.0.0.1:8000'])),
  },
  preview: { host: '127.0.0.1' },
  test: { environment: 'jsdom', restoreMocks: true },
});
