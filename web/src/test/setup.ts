// Shared setup for component tests. Loaded before every test file (see
// `test.setupFiles` in vitest.config.ts). Extends vitest's `expect` with
// @testing-library/jest-dom matchers (toBeInTheDocument, toHaveTextContent, ...)
// so React component tests read naturally.
import "@testing-library/jest-dom/vitest";
