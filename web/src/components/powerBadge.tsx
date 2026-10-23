import { useContext, type ReactNode } from "react";
import Badge from "@cloudscape-design/components/badge";

import { POWER_COLORS } from "../replayMapData";
import { PowerModelContext } from "./powerModelContext";

/**
 * Supplies a `power -> human-readable model label` resolver to every
 * `PowerBadge` in its subtree, so badges can surface the game's per-power
 * model assignment as an accessible tooltip (issue #119 nice-to-have).
 *
 * Pass `resolve` a function that returns `undefined` for powers with no model
 * assignment (those badges render without a tooltip).
 *
 * Exported alongside `PowerBadge` (rather than from the context module) so
 * each file exports only components, satisfying
 * `react-refresh/only-export-components`.
 */
export function PowerModelProvider({
  resolve,
  children,
}: {
  resolve: (power: string) => string | undefined;
  children: ReactNode;
}) {
  return <PowerModelContext.Provider value={resolve}>{children}</PowerModelContext.Provider>;
}

export interface PowerBadgeProps {
  power: string;
  /**
   * Optional explicit tooltip (e.g. the model label for this power in the
   * current game). When omitted, PowerBadge falls back to PowerModelContext.
   */
  tooltip?: string;
}

export function PowerBadge({ power, tooltip }: PowerBadgeProps) {
  const resolveFromContext = useContext(PowerModelContext);
  const resolved = tooltip ?? resolveFromContext?.(power);
  const palette = POWER_COLORS[power];
  return (
    <Badge
      style={
        palette
          ? {
              root: {
                background: palette.background,
                color: palette.color,
                borderColor: palette.borderColor,
              },
            }
          : undefined
      }
      nativeAttributes={
        resolved
          ? {
              title: resolved,
              "aria-label": `${power} — ${resolved}`,
              tabIndex: 0,
            }
          : undefined
      }
    >
      {power}
    </Badge>
  );
}
