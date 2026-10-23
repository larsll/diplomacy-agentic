import { createContext } from "react";

/**
 * Shared React context that lets a parent component (e.g.
 * `ScoreStatisticsPanel`) supply a `power -> human-readable model label`
 * resolver to every `PowerBadge` in its subtree, so each badge can surface
 * the game's per-power model assignment as an accessible tooltip (issue #119)
 * without prop-drilling.
 *
 * The context lives in this non-component `.ts` file (and the provider
 * component lives in `powerBadge.tsx`) so that no single file mixes component
 * and non-component exports, which keeps the
 * `react-refresh/only-export-components` ESLint rule satisfied.
 *
 * `null` means "no resolver present" — `PowerBadge` then renders exactly as
 * it always did (no tooltip, no focus stop), so existing callers are unchanged.
 */
export const PowerModelContext = createContext<((power: string) => string | undefined) | null>(
  null,
);
