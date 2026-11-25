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
