// Turns a game's frame stream into the pictures of an exported map animation. The board comes
// only from BOARD_STATE frames; orders and dislodgements come from the same helpers the Replay
// map uses, so the animation matches what the viewer shows.
//
// Imports are kept free of `./api` so this runs under plain Node (see scripts/export-game-animation.ts).

import type { Frame } from "./api";
import {
  adjustmentsForTab,
  dislodgedForTab,
  ordersForTab,
  withRetreatingUnits,
  type AdjustmentMarks,
  type MapOrder,
  type UnitRef,
} from "./components/replayMapOrders";
import { isBoardPayload, type BoardPayload } from "./components/replayMapSvg";

export interface AnimationFrame {
  label: string;
  board: BoardPayload;
  orders: MapOrder[];
  dislodged: UnitRef[];
  adjustments?: AdjustmentMarks;
}

type Step = "start" | "orders" | "adjudicated" | "result";

const STEP_NAMES: Record<Step, string> = {
  start: "Start",
  orders: "Orders",
  adjudicated: "Results",
  result: "Positions",
};

function phaseKindName(kind: string): string {
  if (/^RETREATS?$/.test(kind)) return "Retreats";
  if (/^ADJUSTMENTS?$/.test(kind)) return "Adjustments";
  return "Movement";
}

/** "1901-SPRING-MOVEMENT" + "orders" -> "1901 | Spring | Movement | Orders"; "1902-FALL-RETREAT" + "adjudicated" -> "1902 | Fall | Retreats | Results". */
export function animationLabel(phase: string, step: Step): string {
  const match = /^(\d+)-([A-Z]+)-(.+)$/.exec(phase);
  if (!match) return phase;
  const season = match[2].charAt(0) + match[2].slice(1).toLowerCase();
  return `${match[1]} | ${season} | ${phaseKindName(match[3])} | ${STEP_NAMES[step]}`;
}

/**
 * Per phase: the requested orders on the starting board, the orders that took effect (with
 * dislodged units striped), then the board after adjudication. A phase's result board is the next
 * phase's starting board, so only the very first phase gets a separate "Start" picture. Steps with
 * nothing to draw (no orders, or a Winter adjustment) are skipped. A retreat phase gets one
 * picture, "Retreats", showing the adjudicated retreats.
 */
export function buildAnimationFrames(frames: Frame[]): AnimationFrame[] {
  const boards = frames.flatMap((frame) =>
    frame.type === "BOARD_STATE" && isBoardPayload(frame.payload) ? [{ phase: frame.phase, board: frame.payload }] : [],
  );
  const pictures: AnimationFrame[] = [];

  boards.forEach(({ phase, board }, index) => {
    const phaseFrames = frames.filter((frame) => frame.phase === phase);
    const { board: orderBoard, retreating } = withRetreatingUnits(board);
    const isRetreatPhase = /-RETREATS?$/.test(phase);

    if (index === 0) pictures.push({ label: animationLabel(phase, "start"), board, orders: [], dislodged: [] });

    const requested = ordersForTab("orders", phaseFrames);
    if (requested.length > 0 && !isRetreatPhase) {
      pictures.push({
        label: animationLabel(phase, "orders"),
        board: orderBoard,
        orders: requested,
        dislodged: retreating,
      });
    }

    const resolved = ordersForTab("cleanup", phaseFrames);
    const dislodged = [...dislodgedForTab("cleanup", phaseFrames), ...retreating];
    if (resolved.length > 0 || dislodged.length > 0) {
      pictures.push({ label: animationLabel(phase, "adjudicated"), board: orderBoard, orders: resolved, dislodged });
    }

    const next = boards[index + 1];

    // New units pop with a burst and disbanded units shrink to a ring, before the clean board follows.
    if (/-ADJUSTMENTS?$/.test(phase)) {
      const { built, builtUnits, disbanded } = adjustmentsForTab("cleanup", phaseFrames);
      if (built.length > 0 || disbanded.length > 0) {
        pictures.push({
          label: animationLabel(phase, "adjudicated"),
          board: { ...board, units: [...board.units, ...builtUnits] },
          orders: [],
          dislodged: [],
          adjustments: { built, disbanded },
        });
      }
    }
    if (next) {
      // Units dislodged this phase are still on the board, awaiting the retreat phase.
      const { board: resultBoard, retreating: awaitingRetreat } = withRetreatingUnits(next.board);
      pictures.push({
        label: animationLabel(phase, "result"),
        board: resultBoard,
        orders: [],
        dislodged: awaitingRetreat,
      });
    }
  });

  return pictures;
}
