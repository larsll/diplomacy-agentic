// Shared setup for component tests. Loaded before every test file (see
// `test.setupFiles` in vitest.config.ts). Extends vitest's `expect` with
// @testing-library/jest-dom matchers (toBeInTheDocument, toHaveTextContent, ...)
// so React component tests read naturally.
import "@testing-library/jest-dom/vitest";

// React 19 requires `IS_REACT_ACT_ENVIRONMENT` to be `true` before calling
// `act(...)` (including the direct `act(advanceTimersByTimeAsync(...))` calls
// that fake-timer tests need). Setting this once here means individual test
// files don't each have to stub it.
(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true;
