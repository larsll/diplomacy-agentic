import type { Frame } from "../api";

export type TurnTabId = "diaries" | "narrator" | "negotiations" | "orders" | "cleanup";

// Maps a DEGRADED_EVENT's originating stage (see cdk/lib/orchestration-stack.ts) to the tab it
// should surface in, so a failed negotiation/order/etc. shows up next to its normal frames.
export const STAGE_TAB: Record<string, TurnTabId> = {
  NARRATION: "narrator",
  DIARY: "diaries",
  NEGOTIATION: "negotiations",
  ORDERS: "orders",
  RETREATS: "orders",
  BUILDS: "orders",
};

// Maps a frame to the turn phase it belongs to: diaries and narration happen at turn start
// (kept on separate tabs, issue #90), then negotiations, then orders, then adjudication/cleanup.
export function tabForFrame(frame: Frame): TurnTabId | null {
  switch (frame.type) {
    case "BOARD_STATE":
    case "MODEL_ATTEMPT":
      return null;
    case "DIARY_ENTRY":
      return "diaries";
    case "NARRATION":
      return "narrator";
    case "MESSAGE":
    case "NEGOTIATION_READY":
    case "NEGOTIATION_PASS":
      return "negotiations";
    case "ORDER_SUBMITTED":
      return "orders";
    case "DEGRADED_EVENT": {
      const stage = (frame.payload as Record<string, unknown>).stage;
      return (typeof stage === "string" && STAGE_TAB[stage]) || "cleanup";
    }
    default:
      return "cleanup";
  }
}

/** Detail tabs in display order. */
export const TAB_ORDER: readonly TurnTabId[] = ["diaries", "narrator", "negotiations", "orders", "cleanup"];

export function groupFramesByTab(frames: Frame[]): Record<TurnTabId, Frame[]> {
  const byTab: Record<TurnTabId, Frame[]> = {
    diaries: [],
    narrator: [],
    negotiations: [],
    orders: [],
    cleanup: [],
  };
  frames.forEach((frame) => {
    const tab = tabForFrame(frame);
    if (tab) byTab[tab].push(frame);
  });
  return byTab;
}

export interface DetailPosition {
  phase: string;
  tab: TurnTabId;
}

/** Every (phase, tab) pair that has frames, in the order a viewer reads them. */
export function detailPositions(frames: Frame[]): DetailPosition[] {
  const phases: string[] = [];
  const tabsByPhase = new Map<string, Set<TurnTabId>>();
  for (const frame of frames) {
    const tab = tabForFrame(frame);
    if (!tab) continue;
    let tabs = tabsByPhase.get(frame.phase);
    if (!tabs) {
      tabs = new Set();
      tabsByPhase.set(frame.phase, tabs);
      phases.push(frame.phase);
    }
    tabs.add(tab);
  }
  return phases.flatMap((phase) =>
    TAB_ORDER.filter((tab) => tabsByPhase.get(phase)?.has(tab)).map((tab) => ({ phase, tab })),
  );
}

/**
 * The position `direction` steps away from `current`, running on into the neighbouring phase when
 * the current one has no more tabs. Null at either end of the game or when `current` is unknown.
 */
export function stepDetail(
  positions: DetailPosition[],
  current: { phase: string | null; tab: TurnTabId | null },
  direction: -1 | 1,
): DetailPosition | null {
  const index = positions.findIndex((p) => p.phase === current.phase && p.tab === current.tab);
  return index < 0 ? null : (positions[index + direction] ?? null);
}

export function str(payload: Record<string, unknown>, key: string): string {
  return payload[key] == null ? "" : String(payload[key]);
}

export function strArray(payload: Record<string, unknown>, key: string): string[] {
  return Array.isArray(payload[key]) ? (payload[key] as string[]) : [];
}

// Renders a submitted/salvaged order. `type` is *expected* to be present, but a malformed
// model tool-call may omit it (issue #71), so the renderer stays defensive: it never emits the
// literal "undefined" and, for a missing type, names the malformed field while still surfacing
// whatever other fields were provided so the bad input is identifiable during replay.
export function formatOrder(order: {
  type?: string;
  location?: string;
  destination?: string;
  unitType?: string;
  source?: string;
  count?: number;
}): string {
  const type = order.type;
  const location = order.location;
  if (type === "WAIVE") {
    return `WAIVE ${order.count ?? 1} build(s)`;
  }
  if (type === "BUILD") {
    return `BUILD ${order.unitType ?? "UNIT"} ${location ?? "?"}`;
  }
  // SUPPORT always names the supported unit's territory (`source`) so it's unambiguous
  // whether this is a defensive hold-support or an offensive move-support, and of whom.
  if (type === "SUPPORT" && order.source) {
    return order.source === order.destination
      ? `${location ?? "?"} SUPPORT HOLD ${order.source}`
      : `${location ?? "?"} SUPPORT ${order.source} -> ${order.destination}`;
  }
  if (type) {
    if (order.destination) {
      return `${type} ${location ?? "?"} -> ${order.destination}`;
    }
    return `${type} ${location ?? "?"}`;
  }
  // `type` is missing: show the malformed field, and retain whatever else we have so the
  // rejected order is still identifiable (rather than collapsing to "undefined ...").
  const parts: string[] = ["(missing type)"];
  if (location) parts.push(location);
  if (order.destination) parts.push(`-> ${order.destination}`);
  if (order.unitType) parts.push(order.unitType);
  if (order.source) parts.push(`(source: ${order.source})`);
  return parts.join(" ");
}
