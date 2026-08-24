import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 后端默认 :8077；开发期把 /api 代理过去（也兼容后端已开启的 CORS）。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
