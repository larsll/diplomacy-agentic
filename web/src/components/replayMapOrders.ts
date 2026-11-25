import type { Frame } from "../api";
import type { TurnTabId } from "./replayFrameHelpers";
import type { BoardPayload } from "./replayMapSvg";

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
 * the orders that took effect on "Adjudication" (minus supports and convoys for moves that did
 * not), and nothing elsewhere.
 */
export function ordersForTab(tab: TurnTabId | null, frames: Frame[]): MapOrder[] {
  if (tab === "orders") return submittedOrders(frames);
  if (tab === "cleanup") {
    const resolved = resolvedOrders(frames);
    return resolved.filter(isSuccessfulOrder).filter((order) => !assistsFailedMove(order, resolved));
  }
  return [];
}

const MOVE_TYPES = new Set(["MOVE", "CONVOY_MOVE"]);

function stripCoast(name: string): string {
  return name.replace(/ (North |South |East )?Coast$/, "");
}

/** A support or convoy "given" for a move that bounced or was not carried out assisted nothing. */
function assistsFailedMove(order: MapOrder, resolved: MapOrder[]): boolean {
  if ((order.type !== "SUPPORT" && order.type !== "CONVOY_TRANSPORT") || !order.source || !order.destination) {
    return false;
  }
  const source = stripCoast(order.source);
  const destination = stripCoast(order.destination);
  if (source === destination) return false;
  const supported = resolved.find(
    (candidate) =>
      MOVE_TYPES.has(candidate.type) &&
      stripCoast(candidate.location) === source &&
      candidate.destination !== undefined &&
      stripCoast(candidate.destination) === destination,
  );
  return supported !== undefined && !isSuccessfulOrder(supported);
}

/**
 * In a retreat phase the BOARD_STATE lists dislodged units apart from `units`, which already holds
 * the units that took their place. They are added back (to be drawn striped) so each retreat arrow
 * starts at a disc of its own colour.
 */
export function withRetreatingUnits(board: BoardPayload): { board: BoardPayload; retreating: UnitRef[] } {
  const listed = (board as { dislodged?: unknown }).dislodged;
  const retreating = Array.isArray(listed)
    ? listed.flatMap((entry: Record<string, unknown> | null) =>
        typeof entry?.power === "string" && typeof entry.type === "string" && typeof entry.location === "string"
          ? [{ power: entry.power, type: entry.type, location: entry.location }]
          : [],
      )
    : [];
  return {
    board: { ...board, units: [...board.units, ...retreating] },
    retreating: retreating.map(({ power, location }) => ({ power, location })),
  };
}

export interface AdjustmentMarks {
  built: UnitRef[];
  disbanded: UnitRef[];
}

export type BuiltUnit = UnitRef & { type: string };

const NO_ADJUSTMENTS: AdjustmentMarks & { builtUnits: BuiltUnit[] } = { built: [], builtUnits: [], disbanded: [] };

/**
 * Builds and disbands to mark on the map: those requested on "Orders", and those carried out on
 * "Adjudication" (including forced civil-disorder disbands).
 */
export function adjustmentsForTab(
  tab: TurnTabId | null,
  frames: Frame[],
): AdjustmentMarks & { builtUnits: BuiltUnit[] } {
  if (tab !== "orders" && tab !== "cleanup") return NO_ADJUSTMENTS;
  const requested = tab === "orders";
  const builtUnits: BuiltUnit[] = [];
  const disbanded: UnitRef[] = [];
  for (const record of requested ? submittedRecords(frames) : resolvedRecords(frames)) {
    const power = String(record.power ?? "");
    const location = String(record.location ?? "");
    if (record.type === "BUILD" && (requested || record.result === "succeeded")) {
      builtUnits.push({ power, location, type: record.unitType === "FLEET" ? "FLEET" : "ARMY" });
    } else if (record.type === "DISBAND" && (requested || record.result === "disbanded")) {
      disbanded.push({ power, location });
    }
  }
  if (builtUnits.length === 0 && disbanded.length === 0) return NO_ADJUSTMENTS;
  return { built: builtUnits.map(({ power, location }) => ({ power, location })), builtUnits, disbanded };
}

/** Units the engine dislodged this phase; only known once adjudication has run. */
export function dislodgedForTab(tab: TurnTabId | null, frames: Frame[]): UnitRef[] {
  if (tab !== "cleanup") return [];
  return resolvedRecords(frames)
    .filter((record) => typeof record.result === "string" && record.result.startsWith("dislodged"))
    .map((record) => ({ power: String(record.power ?? ""), location: String(record.location ?? "") }));
}

function submittedRecords(frames: Frame[]): Record<string, unknown>[] {
  const records: Record<string, unknown>[] = [];
  for (const frame of frames) {
    const payload = asRecord(frame.payload);
    if (!payload) continue;
    const isSalvage = frame.type === "DEGRADED_EVENT" && payload.fallback === "SALVAGE";
    if (frame.type !== "ORDER_SUBMITTED" && !isSalvage) continue;
    const power = typeof payload.power === "string" ? payload.power : "";
    if (!Array.isArray(payload.orders)) continue;
    for (const entry of payload.orders) {
      const record = asRecord(entry);
      if (record) records.push({ power, ...record });
    }
  }
  return records;
}

function submittedOrders(frames: Frame[]): MapOrder[] {
  return submittedRecords(frames).flatMap((record) => {
    const order = toMapOrder(record, "");
    return order ? [order] : [];
  });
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
