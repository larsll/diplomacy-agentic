import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}", "scripts/**/*.test.ts"],
    // Load jest-dom matchers (toBeInTheDocument, toHaveTextContent, ...) before each test file.
    setupFiles: ["./src/test/setup.ts"],
    // Provide a value for `import.meta.env.VITE_API_BASE_URL` so `src/api.ts`'s module-level
    // guard does not throw when tests import it. Individual tests that exercise the real
    // request() path use vi.stubEnv to point at their own mock server if needed.
    env: {
      VITE_API_BASE_URL: "https://test.api.example.com",
    },
    // Only used by `npm run coverage`; plain `vitest run` stays unmeasured and fast.
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.test.{ts,tsx}", "src/test/**", "src/**/__fixtures__/**"],
      reporter: ["text", "html", "lcov", "json-summary"],
      reportsDirectory: "coverage",
    },
  },
});
