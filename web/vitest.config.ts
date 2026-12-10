import path from "node:path";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [svelte({ configFile: false })],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "src"),
      "@tests": path.resolve(import.meta.dirname, "tests"),
    },
    conditions: ["browser"],
  },
  test: {
    environment: "jsdom",
    include: ["tests/unit/**/*.test.ts"],
    setupFiles: ["./tests/setup.ts"],
    coverage: {
      provider: "v8",
      include: [
        "src/locales/**/*.ts",
        "src/ui/**/*.{ts,svelte}",
        "src/features/**/*.{ts,svelte}",
        "src/workbench/**/*.{ts,svelte}",
      ],
      exclude: ["src/generated/**", "**/*.gen.ts"],
      reporter: ["text", "json-summary"],
      // Ratchet from the measured unit baseline. Browser-only code is still counted here.
      thresholds: {
        lines: 75.9,
        functions: 72.1,
        statements: 73.7,
        branches: 70.3,
      },
    },
  },
});
