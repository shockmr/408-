import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

// 版本号以 package.json 为唯一来源，构建时注入 __APP_VERSION__，避免两处手改不同步
const pkg = JSON.parse(readFileSync(fileURLToPath(new URL('./package.json', import.meta.url)), 'utf8'))

// https://vite.dev/config/
export default defineConfig({
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      // 生产环境由 Caddy 把 /kaoyan-api/* 代理到后端（见 DEPLOY.md）。
      // 开发时没有 Caddy，这里补一份等价的代理，前端代码就不用区分环境。
      // rewrite 去掉 /kaoyan-api 前缀，后端实际路径是 /api/v1/xxx。
      '/kaoyan-api': {
        target: 'http://127.0.0.1:8001',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/kaoyan-api/, ''),
      },
    },
  },
})