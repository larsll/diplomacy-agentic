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
