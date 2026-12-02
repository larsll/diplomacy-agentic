import { useEffect, useMemo, useRef, useState } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Icon from "@cloudscape-design/components/icon";
import SpaceBetween from "@cloudscape-design/components/space-between";

import {
  groupTurnsByYear,
  turnLabel,
  yearOf,
  type NavigatorTurn,
} from "./turnNavigatorHelpers";

const LIST_STYLE = { listStyle: "none", margin: 0, padding: 0 } as const;
const ROW_STYLE = { display: "flex", alignItems: "flex-start", gap: "8px", padding: "3px 0" } as const;
// Label and markers share one wrapping block, so a badge that doesn't fit wraps under the label
// text instead of under the row's icon.
const ROW_TEXT_STYLE = { display: "flex", flexWrap: "wrap", alignItems: "center", gap: "2px 8px" } as const;

function Markers({ degraded, eliminated, gameEnd }: Omit<NavigatorTurn, "phase" | "failed">) {
  if (degraded === 0 && !eliminated && !gameEnd) return null;
  return (
    <SpaceBetween direction="horizontal" size="xxs">
      {degraded > 0 ? (
        <span title={`${degraded} degraded`} aria-label={`${degraded} degraded`} role="img">
          <Badge color="red">{degraded}</Badge>
        </span>
      ) : null}
      {eliminated ? <Badge color="grey">Elimination</Badge> : null}
      {gameEnd ? <Badge color="blue">Game end</Badge> : null}
    </SpaceBetween>
  );
}

function TurnStatusIcon({ turn, inProgress }: { turn: NavigatorTurn; inProgress: boolean }) {
  if (inProgress) return <Icon name="status-in-progress" variant="link" />;
  if (turn.failed) return <Icon name="status-negative" variant="error" />;
  if (turn.degraded > 0) return <Icon name="status-warning" variant="warning" />;
  return <Icon name="status-positive" variant="success" />;
}

function summarizeYear(turns: NavigatorTurn[]): Omit<NavigatorTurn, "phase" | "failed"> {
  return {
    degraded: turns.reduce((sum, turn) => sum + turn.degraded, 0),
    eliminated: turns.some((turn) => turn.eliminated),
    gameEnd: turns.some((turn) => turn.gameEnd),
  };
}

/**
 * Compact, scrollable list of a game's turns grouped into collapsible years, with previous/next
 * controls. The selected turn's year is kept open and the selected turn is scrolled into view.
 */
export default function TurnNavigator({
  turns,
  selectedPhase,
  onSelectPhase,
  loading = false,
}: {
  turns: NavigatorTurn[];
  selectedPhase: string | null;
  onSelectPhase: (phase: string) => void;
  /** More frames are still arriving, so the last turn may not be complete yet. */
  loading?: boolean;
}) {
  const groups = useMemo(() => groupTurnsByYear(turns), [turns]);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  const [lastSelectedYear, setLastSelectedYear] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  // Open the selected turn's year whenever the selection moves into a different one, without
  // overriding years the viewer has opened or closed since.
  const selectedYear = yearOf(selectedPhase);
  if (selectedYear !== lastSelectedYear) {
    setLastSelectedYear(selectedYear);
    if (selectedYear !== null) setExpanded(new Set([...expanded, `year:${selectedYear}`]));
  }

  useEffect(() => {
    scrollRef.current
      ?.querySelector('[data-selected="true"]')
      ?.scrollIntoView?.({ block: "nearest" });
  }, [selectedPhase]);

  function toggleYear(id: string) {
    const next = new Set(expanded);
    if (!next.delete(id)) next.add(id);
    setExpanded(next);
  }

  const lastTurn = turns[turns.length - 1];
  const index = turns.findIndex((turn) => turn.phase === selectedPhase);

  return (
    <SpaceBetween size="xs">
      <SpaceBetween direction="horizontal" size="xs">
        <Button
          variant="icon"
          iconName="treeview-expand"
          ariaLabel="Expand all years"
          onClick={() => setExpanded(new Set(groups.map((group) => group.id)))}
        />
        <Button
          variant="icon"
          iconName="treeview-collapse"
          ariaLabel="Collapse all years"
          onClick={() => setExpanded(new Set())}
        />
        <Button
          variant="icon"
          iconName="angle-up"
          ariaLabel="Previous turn"
          disabled={index <= 0}
          onClick={() => onSelectPhase(turns[index - 1].phase)}
        />
        <Button
          variant="icon"
          iconName="angle-down"
          ariaLabel="Next turn"
          disabled={index < 0 || index >= turns.length - 1}
          onClick={() => onSelectPhase(turns[index + 1].phase)}
        />
      </SpaceBetween>
      <div ref={scrollRef} style={{ maxHeight: "70vh", overflowY: "auto" }}>
        <ul aria-label="Turns by year" style={LIST_STYLE}>
          {groups.map((group) => {
            const open = expanded.has(group.id);
            return (
              <li key={group.id}>
                <div style={{ ...ROW_STYLE, alignItems: "center" }}>
                  <Button
                    variant="icon"
                    iconName={open ? "caret-down-filled" : "caret-right-filled"}
                    ariaLabel={`${open ? "Collapse" : "Expand"} ${group.label}`}
                    ariaExpanded={open}
                    onClick={() => toggleYear(group.id)}
                  />
                  <span style={ROW_TEXT_STYLE}>
                    <Button
                      variant="inline-link"
                      onClick={() => {
                        setExpanded(new Set([...expanded, group.id]));
                        onSelectPhase(group.turns[0].phase);
                      }}
                    >
                      <Box fontWeight="bold" color="inherit">
                        {group.label}
                      </Box>
                    </Button>
                    {open ? null : <Markers {...summarizeYear(group.turns)} />}
                  </span>
                </div>
                {open ? (
                  <ul style={{ ...LIST_STYLE, paddingLeft: "28px" }}>
                    {group.turns.map((turn) => {
                      const selected = turn.phase === selectedPhase;
                      return (
                        <li key={turn.phase} style={ROW_STYLE}>
                          <TurnStatusIcon turn={turn} inProgress={loading && turn === lastTurn} />
                          <span
                            style={ROW_TEXT_STYLE}
                            data-selected={selected}
                            aria-current={selected ? "true" : undefined}
                          >
                            <Button variant="inline-link" onClick={() => onSelectPhase(turn.phase)}>
                              <Box
                                fontWeight={selected ? "bold" : "normal"}
                                color={selected ? "text-status-info" : "inherit"}
                              >
                                {turnLabel(turn.phase)}
                              </Box>
                            </Button>
                            <Markers {...turn} />
                          </span>
                        </li>
                      );
                    })}
                  </ul>
                ) : null}
              </li>
            );
          })}
        </ul>
      </div>
    </SpaceBetween>
  );
}
