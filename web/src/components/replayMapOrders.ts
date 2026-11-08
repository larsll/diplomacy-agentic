import type { Frame } from "../api";
import type { TurnTabId } from "./replayFrameHelpers";

export interface MapOrder {
  type: string;
  location: string;
  power: string;
  unitType?: string;
  source?: string;
  destination?: string;
  result?: string;
}

// `result` strings written by the engine (engine/adjudicator/movement.py and retreats.py) for an
// order that took effect. Anything else (bounced, dislodged, cut, disrupted, skipped) did not.
const SUCCESS_RESULTS: Record<string, readonly string[]> = {
  MOVE: ["succeeded"],
  CONVOY_MOVE: ["succeeded"],
  RETREAT: ["succeeded"],
  SUPPORT: ["support given"],
  CONVOY_TRANSPORT: ["convoy succeeded"],
  HOLD: ["held"],
};

const DRAWN_TYPES = new Set(Object.keys(SUCCESS_RESULTS));

export interface UnitRef {
  power: string;
  location: string;
}

export function isSuccessfulOrder(order: Pick<MapOrder, "type" | "result">): boolean {
  return SUCCESS_RESULTS[order.type]?.includes(order.result ?? "") ?? false;
}

/**
 * Orders to draw on the map for the selected detail tab: every submitted order on "Orders", only
 * the orders that took effect on "Adjudication", and nothing elsewhere.
 */
export function ordersForTab(tab: TurnTabId | null, frames: Frame[]): MapOrder[] {
  if (tab === "orders") return submittedOrders(frames);
  if (tab === "cleanup") return resolvedOrders(frames).filter(isSuccessfulOrder);
  return [];
}

/** Units the engine dislodged this phase; only known once adjudication has run. */
export function dislodgedForTab(tab: TurnTabId | null, frames: Frame[]): UnitRef[] {
  if (tab !== "cleanup") return [];
  return resolvedRecords(frames)
    .filter((record) => typeof record.result === "string" && record.result.startsWith("dislodged"))
    .map((record) => ({ power: String(record.power ?? ""), location: String(record.location ?? "") }));
}

function submittedOrders(frames: Frame[]): MapOrder[] {
  const orders: MapOrder[] = [];
  for (const frame of frames) {
    const payload = asRecord(frame.payload);
    if (!payload) continue;
    const isSalvage = frame.type === "DEGRADED_EVENT" && payload.fallback === "SALVAGE";
    if (frame.type !== "ORDER_SUBMITTED" && !isSalvage) continue;
    const power = typeof payload.power === "string" ? payload.power : "";
    if (!Array.isArray(payload.orders)) continue;
    for (const entry of payload.orders) {
      const order = toMapOrder(entry, power);
      if (order) orders.push(order);
    }
  }
  return orders;
}

function resolvedRecords(frames: Frame[]): Record<string, unknown>[] {
  const records: Record<string, unknown>[] = [];
  for (const frame of frames) {
    if (frame.type !== "RESOLUTION" || !Array.isArray(frame.payload)) continue;
    for (const entry of frame.payload) {
      const record = asRecord(entry);
      if (record) records.push(record);
    }
  }
  return records;
}

function resolvedOrders(frames: Frame[]): MapOrder[] {
  return resolvedRecords(frames).flatMap((record) => {
    const order = toMapOrder(record, typeof record.power === "string" ? record.power : "");
    return order ? [order] : [];
  });
}

function toMapOrder(value: unknown, power: string): MapOrder | null {
  const record = asRecord(value);
  if (!record || typeof record.type !== "string" || !DRAWN_TYPES.has(record.type)) return null;
  if (typeof record.location !== "string") return null;
  const optional = (key: string) => (typeof record[key] === "string" ? (record[key] as string) : undefined);
  return {
    type: record.type,
    location: record.location,
    power: optional("power") ?? power,
    unitType: optional("unitType"),
    source: optional("source"),
    destination: optional("destination"),
    result: optional("result"),
  };
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}
