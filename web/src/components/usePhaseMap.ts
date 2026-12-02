import { useCallback, useMemo, useState } from "react";

import type { Frame } from "../api";
import type { TurnTabId } from "./replayFrameHelpers";
import { adjustmentsForTab, dislodgedForTab, ordersForTab, withRetreatingUnits } from "./replayMapOrders";
import type { BoardPayload } from "./replayMapSvg";

/**
 * Map inputs for one selected phase, shared by the completed-game and live views so they cannot
 * drift apart: the Orders and Adjudication detail tabs draw their orders, dislodged units, builds
 * and disbands on the board of that phase.
 */
export function usePhaseMap(
  board: BoardPayload | null | undefined,
  phaseFrames: Frame[],
  phase: string | null,
) {
  const [reported, setReported] = useState<{ phase: string | null; tab: TurnTabId | null }>({
    phase: null,
    tab: null,
  });
  // The detail tabs report their active tab after rendering. A tab reported for another phase is
  // ignored, so switching phases never draws the new phase's orders for the previous phase's tab.
  const activeDetailTab = reported.phase === phase ? reported.tab : null;
  const setActiveDetailTab = useCallback(
    (tab: TurnTabId | null) => setReported({ phase, tab }),
    [phase],
  );

  const orders = useMemo(
    () => ordersForTab(activeDetailTab, phaseFrames),
    [activeDetailTab, phaseFrames],
  );

  const adjustments = useMemo(
    () => adjustmentsForTab(activeDetailTab, phaseFrames),
    [activeDetailTab, phaseFrames],
  );

  // New units are not on the starting board yet, so they are added for the map to mark.
  const mapBoard = useMemo(() => {
    if (!board) return null;
    const { board: withRetreats, retreating } = withRetreatingUnits(board);
    return { board: { ...withRetreats, units: [...withRetreats.units, ...adjustments.builtUnits] }, retreating };
  }, [board, adjustments]);

  const dislodged = useMemo(
    () => [...dislodgedForTab(activeDetailTab, phaseFrames), ...(mapBoard?.retreating ?? [])],
    [activeDetailTab, phaseFrames, mapBoard],
  );

  return { activeDetailTab, setActiveDetailTab, board: mapBoard?.board, orders, dislodged, adjustments };
}
