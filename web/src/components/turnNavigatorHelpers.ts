import { useEffect } from "react";

import { parsePhase } from "../liveView";

export interface NavigatorTurn {
  phase: string;
  degraded: number;
  eliminated: boolean;
  gameEnd: boolean;
  /** The game was stopped or aborted in this phase. */
  failed: boolean;
}

export interface YearGroup {
  kind: "year";
  id: string;
  label: string;
  turns: NavigatorTurn[];
}

export interface TurnLeaf {
  kind: "turn";
  id: string;
  turn: NavigatorTurn;
}

export type TreeNode = YearGroup | TurnLeaf;

const OTHER_YEAR = "Other";

/** Groups turns by game year, keeping the order in which the turns were played. */
export function groupTurnsByYear(turns: NavigatorTurn[]): YearGroup[] {
  const groups: YearGroup[] = [];
  for (const turn of turns) {
    const label = /^(\d+)-/.exec(turn.phase)?.[1] ?? OTHER_YEAR;
    const last = groups[groups.length - 1];
    if (last && last.label === label) {
      last.turns.push(turn);
    } else {
      groups.push({ kind: "year", id: `year:${label}`, label, turns: [turn] });
    }
  }
  return groups;
}

/** "1901-FALL-MOVEMENT" → "Fall — Movement" (the year is already shown by the group). */
export function turnLabel(phase: string): string {
  const info = parsePhase(phase);
  return info ? info.label.slice(String(info.year).length + 1) : phase;
}

export function yearOf(phase: string | null): string | null {
  if (phase === null) return null;
  return /^(\d+)-/.exec(phase)?.[1] ?? OTHER_YEAR;
}

// Elements that use the arrow keys themselves; the shortcuts stay out of their way.
const KEY_OWNERS =
  'input, textarea, select, [contenteditable="true"], [role="tree"], [role="tablist"], [role="listbox"], [role="menu"], [role="dialog"], [role="slider"]';

export type DetailStep = { previous: (() => void) | null; next: (() => void) | null };

/**
 * Up/Down step turns and Left/Right step detail tabs, unless the key belongs to a focused control.
 * Lives outside the navigator so it works while the navigation panel is collapsed.
 */
export function useTurnKeyboardShortcuts(
  turns: NavigatorTurn[],
  selectedPhase: string | null,
  onSelectPhase: (phase: string) => void,
  detailStep?: DetailStep,
) {
  const index = turns.findIndex((turn) => turn.phase === selectedPhase);
  const previousPhase = index > 0 ? turns[index - 1].phase : null;
  const nextPhase = index >= 0 && index < turns.length - 1 ? turns[index + 1].phase : null;
  const detailPrevious = detailStep?.previous ?? null;
  const detailNext = detailStep?.next ?? null;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest(KEY_OWNERS)) return;
      const action = {
        ArrowUp: previousPhase ? () => onSelectPhase(previousPhase) : null,
        ArrowDown: nextPhase ? () => onSelectPhase(nextPhase) : null,
        ArrowLeft: detailPrevious,
        ArrowRight: detailNext,
      }[event.key];
      if (!action) return;
      event.preventDefault();
      action();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [previousPhase, nextPhase, detailPrevious, detailNext, onSelectPhase]);
}
