import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": process.env.UNDERCOVER_API ?? "http://127.0.0.1:8000" },
  },
  build: {
    rolldownOptions: {
      output: {
        // The libraries change less often than our pages do.
        codeSplitting: {
          groups: [{ name: "libraries", test: /node_modules/ }],
        },
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./test-setup.ts"],
    env: {
      VITE_SUPABASE_URL: "http://supabase.test",
      VITE_SUPABASE_PUBLISHABLE_KEY: "a-publishable-key",
    },
    coverage: {
      include: ["src/**"],
      exclude: ["src/main.tsx"],
      thresholds: { statements: 80 },
    },
  },
});
