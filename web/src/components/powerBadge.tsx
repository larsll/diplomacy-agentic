import Badge from "@cloudscape-design/components/badge";

import { POWER_COLORS } from "../replayMapData";

export function PowerBadge({ power }: { power: string }) {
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
    >
      {power}
    </Badge>
  );
}
