import { useEffect, useMemo, useRef, useState } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Icon from "@cloudscape-design/components/icon";
import SpaceBetween from "@cloudscape-design/components/space-between";
import TreeView from "@cloudscape-design/components/tree-view";

import {
  groupTurnsByYear,
  turnLabel,
  yearOf,
  type DetailStep,
  type NavigatorTurn,
  type TreeNode,
} from "./turnNavigatorHelpers";

function Markers({ degraded, eliminated, gameEnd }: Omit<NavigatorTurn, "phase" | "failed">) {
  if (degraded === 0 && !eliminated && !gameEnd) return null;
  return (
    <SpaceBetween direction="horizontal" size="xxs">
      {degraded > 0 ? (
        <span title={`${degraded} degraded`} aria-label={`${degraded} degraded`} role="img">
          <Badge color="red">{degraded}</Badge>
        </span>
      ) : null}
      {eliminated ? (
        <span title="Elimination" aria-label="Elimination" role="img">
          <Badge color="grey">X</Badge>
        </span>
      ) : null}
      {gameEnd ? (
        <span title="Game end" aria-label="Game end" role="img">
          <Badge color="blue">E</Badge>
        </span>
      ) : null}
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
  detailStep,
}: {
  turns: NavigatorTurn[];
  selectedPhase: string | null;
  onSelectPhase: (phase: string) => void;
  /** More frames are still arriving, so the last turn may not be complete yet. */
  loading?: boolean;
  /** Steps through the detail tabs, running into the next phase's tabs; null = nothing that way. */
  detailStep?: DetailStep;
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

  const lastTurn = turns[turns.length - 1];
  const index = turns.findIndex((turn) => turn.phase === selectedPhase);
  const previousPhase = index > 0 ? turns[index - 1].phase : null;
  const nextPhase = index >= 0 && index < turns.length - 1 ? turns[index + 1].phase : null;

  return (
    <SpaceBetween size="xs">
      <SpaceBetween direction="horizontal" size="l">
        <SpaceBetween direction="horizontal" size="xs">
          <Button
            iconName="treeview-expand"
            ariaLabel="Expand all years"
            onClick={() => setExpanded(new Set(groups.map((group) => group.id)))}
          />
          <Button
            iconName="treeview-collapse"
            ariaLabel="Collapse all years"
            onClick={() => setExpanded(new Set())}
          />
        </SpaceBetween>
        <SpaceBetween direction="horizontal" size="xs">
          <Button
            iconName="angle-up"
            ariaLabel="Previous turn"
            disabled={!previousPhase}
            onClick={() => previousPhase && onSelectPhase(previousPhase)}
          />
          <Button
            iconName="angle-down"
            ariaLabel="Next turn"
            disabled={!nextPhase}
            onClick={() => nextPhase && onSelectPhase(nextPhase)}
          />
        </SpaceBetween>
        {detailStep ? (
          <SpaceBetween direction="horizontal" size="xs">
            <Button
              iconName="angle-left"
              ariaLabel="Previous tab"
              disabled={!detailStep.previous}
              onClick={() => detailStep.previous?.()}
            />
            <Button
              iconName="angle-right"
              ariaLabel="Next tab"
              disabled={!detailStep.next}
              onClick={() => detailStep.next?.()}
            />
          </SpaceBetween>
        ) : null}
      </SpaceBetween>
      <div ref={scrollRef} style={{ maxHeight: "70vh", overflowY: "auto" }}>
        <TreeView<TreeNode>
          ariaLabel="Turns by year"
          connectorLines="vertical"
          items={groups}
          expandedItems={[...expanded]}
          onItemToggle={({ detail }) => {
            const next = new Set(expanded);
            if (detail.expanded) next.add(detail.id);
            else next.delete(detail.id);
            setExpanded(next);
          }}
          getItemId={(node) => node.id}
          getItemChildren={(node) =>
            node.kind === "year"
              ? node.turns.map((turn) => ({ kind: "turn", id: turn.phase, turn }))
              : undefined
          }
          renderItem={(node) => {
            if (node.kind === "year") {
              return {
                content: (
                  <SpaceBetween direction="horizontal" size="xs">
                    <Button
                      variant="inline-link"
                      onClick={() => {
                        setExpanded(new Set([...expanded, node.id]));
                        onSelectPhase(node.turns[0].phase);
                      }}
                    >
                      <Box fontWeight="bold" color="inherit">
                        {node.label}
                      </Box>
                    </Button>
                    {expanded.has(node.id) ? null : <Markers {...summarizeYear(node.turns)} />}
                  </SpaceBetween>
                ),
              };
            }
            const selected = node.turn.phase === selectedPhase;
            return {
              icon: <TurnStatusIcon turn={node.turn} inProgress={loading && node.turn === lastTurn} />,
              content: (
                <span data-selected={selected} aria-current={selected ? "true" : undefined}>
                  <SpaceBetween direction="horizontal" size="xs">
                    <Button variant="inline-link" onClick={() => onSelectPhase(node.turn.phase)}>
                      <Box
                        fontWeight={selected ? "bold" : "normal"}
                        color={selected ? "text-status-info" : "inherit"}
                      >
                        {turnLabel(node.turn.phase)}
                      </Box>
                    </Button>
                    <Markers {...node.turn} />
                  </SpaceBetween>
                </span>
              ),
            };
          }}
        />
      </div>
    </SpaceBetween>
  );
}
