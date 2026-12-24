import { fileURLToPath } from "node:url";
import path from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const here = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  base: "/static/",
  plugins: [react()],
  resolve: {
    alias: {
      "@snodo/dispatch-core": path.resolve(
        here,
        "../snodo-dispatch-core/src/index.ts",
      ),
    },
  },
  publicDir: false,
  build: {
    outDir: path.resolve(here, "../../snodo/web/static"),
    emptyOutDir: false,
    copyPublicDir: false,
    cssCodeSplit: false,
    rollupOptions: {
      input: path.resolve(here, "src/main.tsx"),
      output: {
        entryFileNames: "chat.js",
        chunkFileNames: "chat-[name].js",
        assetFileNames: (assetInfo) => {
          const name = assetInfo.names?.[0] ?? "";
          return name.endsWith(".css") ? "chat.css" : "chat.[ext]";
        },
        inlineDynamicImports: true,
      },
    },
  },
});
