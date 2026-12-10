import { defineConfig } from 'vite';
const target = process.env.API_TARGET || 'http://localhost:8080';
export default defineConfig({server: {host: '0.0.0.0', proxy: Object.fromEntries(['/api/v1', '/healthz', '/readyz'].map(path => [path, {target, changeOrigin: true}]))}});
