/*
 * @Author: 张浩 386708307@qq.com
 * @Date: 2026-10-21 10:43:19
 * @LastEditors: 张浩 386708307@qq.com
 * @LastEditTime: 2026-10-22 10:50:37
 * @FilePath: /knowledge-copilot-web/vite.config.ts
 * @Description: 这是默认设置,请设置`customMade`, 打开koroFileHeader查看配置 进行设置: https://github.com/OBKoro1/koro1FileHeader/wiki/%E9%85%8D%E7%BD%AE
 */
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath, URL } from "node:url";

// 后端默认跑在 8000；若被占用可用 BACKEND_PORT 覆盖
const backendPort = process.env.BACKEND_PORT ?? "8001";

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  server: {
    // 显式绑 IPv4 回环：默认在部分环境只监听 ::1，127.0.0.1 与 localhost 行为不一致
    host: "127.0.0.1",
    port: 5174,
    // 开发期同源代理：浏览器只跟 5174 说话，由 Vite 转发到后端，天然没有 CORS 问题
    // （后端 core/config.py 的 cors_origins 默认也已放行 http://localhost:5174，双保险）
    proxy: {
      "/api": {
        target: `http://127.0.0.1:${backendPort}`,
        changeOrigin: true,
      },
    },
  },
});
