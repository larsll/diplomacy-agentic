import type { Frame } from "../api";

export type TurnTabId = "narrator" | "negotiations" | "orders" | "cleanup";

// Maps a DEGRADED_EVENT's originating stage (see cdk/lib/orchestration-stack.ts) to the tab it
// should surface in, so a failed negotiation/order/etc. shows up next to its normal frames.
export const STAGE_TAB: Record<string, TurnTabId> = {
  NARRATION: "narrator",
  DIARY: "narrator",
  NEGOTIATION: "negotiations",
  ORDERS: "orders",
  RETREATS: "orders",
  BUILDS: "orders",
};

// Maps a frame to the turn phase it belongs to: narration/diaries happen at turn start,
// then negotiations, then orders, then adjudication/cleanup.
export function tabForFrame(frame: Frame): TurnTabId | null {
  switch (frame.type) {
    case "BOARD_STATE":
      return null;
    case "NARRATION":
    case "DIARY_ENTRY":
      return "narrator";
    case "MESSAGE":
    case "NEGOTIATION_READY":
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

export function formatOrder(order: {
  type: string;
  location: string;
  destination?: string;
  unitType?: string;
  source?: string;
}): string {
  if (order.type === "BUILD") {
    return `BUILD ${order.unitType ?? "UNIT"} ${order.location}`;
  }
  // SUPPORT always names the supported unit's territory (`source`) so it's unambiguous
  // whether this is a defensive hold-support or an offensive move-support, and of whom.
  if (order.type === "SUPPORT" && order.source) {
    return order.source === order.destination
      ? `${order.location} SUPPORT HOLD ${order.source}`
      : `${order.location} SUPPORT ${order.source} -> ${order.destination}`;
  }
  if (order.destination) {
    return `${order.type} ${order.location} -> ${order.destination}`;
  }
  return `${order.type} ${order.location}`;
}
