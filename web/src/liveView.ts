// Pure projection layer for the live "situation room" view (issue 31).
//
// These functions turn the raw, sequence-ordered `Frame` stream (written by the
// orchestration state machine) into the display model the live view renders.
// They are intentionally free of React and DOM so they can be unit-tested
// directly against captured frame sequences.
//
// Authority: the board is only ever read from `BOARD_STATE` frames (the
// authoritative, adjudicated snapshots written by pydip-backed adjudication).
// We never derive unit positions or supply centers from orders/resolutions here
// — `pydip` remains the sole adjudication authority (see ADR 0001).

import type { Frame, ModelCatalogEntry, ModelRef } from "./api";
import { findCatalogEntry, hasMeteredPricing } from "./api";
import { isBoardPayload } from "./components/replayMapSvg";
import type { BoardPayload } from "./components/replayMapSvg";

export interface TokenUsageTotals {
  modelCallCount: number;
  inputTokens: number;
  outputTokens: number;
  cacheReadInputTokens: number;
  cacheWriteInputTokens: number;
}

export interface TokenUsageRow {
  actor: string;
  thisTurn: TokenUsageTotals;
  accumulated: TokenUsageTotals;
}

export interface TokenUsagePricing {
  inputPricePer1k: number;
  outputPricePer1k: number;
  cacheReadPricePer1k?: number;
  cacheWritePricePer1k?: number;
}

const EMPTY_TOKEN_USAGE: TokenUsageTotals = {
  modelCallCount: 0,
  inputTokens: 0,
  outputTokens: 0,
  cacheReadInputTokens: 0,
  cacheWriteInputTokens: 0,
};

function tokenUsage(payload: unknown): TokenUsageTotals | null {
  if (!payload || typeof payload !== "object") return null;
  const value = (payload as Record<string, unknown>).tokenUsage;
  if (!value || typeof value !== "object") return null;
  const usage = value as Record<string, unknown>;
  const fields = [
    "inputTokens",
    "outputTokens",
    "cacheReadInputTokens",
    "cacheWriteInputTokens",
  ] as const;
  if (!fields.every((field) => typeof usage[field] === "number")) return null;
  return {
    modelCallCount: typeof usage.modelCallCount === "number" ? usage.modelCallCount : 0,
    inputTokens: usage.inputTokens as number,
    outputTokens: usage.outputTokens as number,
    cacheReadInputTokens: usage.cacheReadInputTokens as number,
    cacheWriteInputTokens: usage.cacheWriteInputTokens as number,
  };
}

function addTokenUsage(total: TokenUsageTotals, usage: TokenUsageTotals): TokenUsageTotals {
  return {
    modelCallCount: total.modelCallCount + usage.modelCallCount,
    inputTokens: total.inputTokens + usage.inputTokens,
    outputTokens: total.outputTokens + usage.outputTokens,
    cacheReadInputTokens: total.cacheReadInputTokens + usage.cacheReadInputTokens,
    cacheWriteInputTokens: total.cacheWriteInputTokens + usage.cacheWriteInputTokens,
  };
}

/** Match backend spend accounting: cache usage is a subset of input tokens. */
export function calculateTokenUsageCost(
  usage: TokenUsageTotals,
  pricing: TokenUsagePricing,
): number {
  const cacheReadPrice = pricing.cacheReadPricePer1k ?? pricing.inputPricePer1k;
  const cacheWritePrice = pricing.cacheWritePricePer1k ?? pricing.inputPricePer1k;
  const uncachedInputTokens = Math.max(
    0,
    usage.inputTokens - usage.cacheReadInputTokens - usage.cacheWriteInputTokens,
  );
  return (
    uncachedInputTokens * pricing.inputPricePer1k +
    usage.outputTokens * pricing.outputPricePer1k +
    usage.cacheReadInputTokens * cacheReadPrice +
    usage.cacheWriteInputTokens * cacheWritePrice
  ) / 1_000;
}

export interface TokenUsageCost {
  /** USD cost, or null when it is unknown (model unresolved, unpriced, or subscription-billed). */
  costUsd: number | null;
  subscription: boolean;
}

/**
 * Cost of token usage for one model, resolved by (provider, modelId) against the catalog.
 * Unresolved, unpriced and subscription-billed models yield null rather than zero.
 */
export function tokenUsageCostForModel(
  catalog: ModelCatalogEntry[],
  model: ModelRef | undefined,
  usage: TokenUsageTotals,
): TokenUsageCost {
  const entry = model ? findCatalogEntry(catalog, model) : undefined;
  if (entry?.billing === "subscription") return { costUsd: null, subscription: true };
  if (!hasMeteredPricing(entry)) return { costUsd: null, subscription: false };
  return { costUsd: calculateTokenUsageCost(usage, entry), subscription: false };
}

/** Format a USD cost; an unknown cost is "n/a", never $0. */
export function formatCostUsd(value: number | null | undefined): string {
  return typeof value !== "number"
    ? "n/a"
    : value.toLocaleString("en-US", {
        style: "currency",
        currency: "USD",
        minimumFractionDigits: 4,
        maximumFractionDigits: 4,
      });
}

export function tokenUsageActor(frame: Frame, payload: Record<string, unknown>): string {
  if (frame.type === "NARRATION") return "NARRATOR";
  if (frame.type === "MESSAGE") return String(payload.from ?? "NARRATOR");
  return typeof payload.power === "string" ? payload.power : "NARRATOR";
}

/**
 * Identity of the logical agent request behind a frame. A negotiation turn writes one MESSAGE
 * frame per message (and one NEGOTIATION_READY), all carrying the same turn-level token usage, so
 * they share one key per power and round. READY frames written before they carried `round` fall
 * back to a per-phase key.
 */
export function logicalTurnKey(frame: Frame, payload: Record<string, unknown>): string {
  if (frame.type === "MESSAGE") {
    return `${frame.phase}:NEGOTIATION:${payload.from}:${payload.round}`;
  }
  if (frame.type === "NEGOTIATION_READY") {
    if (payload.round === undefined || payload.round === null) {
      return `${frame.phase}:NEGOTIATION_READY:${payload.power}`;
    }
    return `${frame.phase}:NEGOTIATION:${payload.power}:${payload.round}`;
  }
  return frame.sequence;
}

/** Aggregate token telemetry once per logical turn, with per-actor turn and cumulative totals. */
export function aggregateTokenUsage(
  frames: Frame[],
  selectedPhase: string,
  powers: string[],
): TokenUsageRow[] {
  const usageByTurn = new Map<
    string,
    { phase: string; actor: string; usage: TokenUsageTotals }
  >();
  for (const frame of frames) {
    const usage = tokenUsage(frame.payload);
    if (!usage) continue;
    const payload = frame.payload as Record<string, unknown>;
    usageByTurn.set(logicalTurnKey(frame, payload), {
      phase: frame.phase,
      actor: tokenUsageActor(frame, payload),
      usage,
    });
  }

  const rows = new Map<string, TokenUsageRow>(
    [...powers, "NARRATOR", "TOTAL"].map((actor) => [
      actor,
      { actor, thisTurn: EMPTY_TOKEN_USAGE, accumulated: EMPTY_TOKEN_USAGE },
    ]),
  );
  for (const { phase, actor, usage } of usageByTurn.values()) {
    const row = rows.get(actor) ?? {
      actor,
      thisTurn: EMPTY_TOKEN_USAGE,
      accumulated: EMPTY_TOKEN_USAGE,
    };
    row.accumulated = addTokenUsage(row.accumulated, usage);
    if (phase === selectedPhase) row.thisTurn = addTokenUsage(row.thisTurn, usage);
    rows.set(actor, row);
  }
  const actorRows = [...rows.values()].filter((row) => row.actor !== "TOTAL");
  const total = actorRows.reduce<TokenUsageRow>(
    (totalRow, row) => ({
      actor: "TOTAL",
      thisTurn: addTokenUsage(totalRow.thisTurn, row.thisTurn),
      accumulated: addTokenUsage(totalRow.accumulated, row.accumulated),
    }),
    { actor: "TOTAL", thisTurn: EMPTY_TOKEN_USAGE, accumulated: EMPTY_TOKEN_USAGE },
  );
  return [...actorRows, total];
}

// ---------------------------------------------------------------------------
// Phase model
// ---------------------------------------------------------------------------

export type Season = "SPRING" | "FALL" | "WINTER";

/** A human-readable interpretation of a raw `frame.phase` identifier. */
export interface PhaseInfo {
  year: number;
  season: Season;
  /** The raw step token, e.g. "NEGOTIATION", "MOVEMENT", "RETREAT", "ADJUSTMENT". */
  step: string;
  /** 1-based negotiation round when `step === "NEGOTIATION"`, otherwise null. */
  round: number | null;
  /** The configured negotiation round count, when one was supplied, else null. */
  maxRounds: number | null;
  /** A short, human-readable label, e.g. "1901 Spring — Negotiation, round 2 of 3". */
  label: string;
}

function seasonName(season: Season): string {
  return season.charAt(0) + season.slice(1).toLowerCase();
}

const STEP_LABEL: Record<string, string> = {
  NEGOTIATION: "Negotiation",
  MOVEMENT: "Movement",
  RETREAT: "Retreat",
  ADJUSTMENT: "Adjustment",
};

/**
 * Parse a raw phase string (e.g. "1901-SPRING-NEGOTIATION-R2") into a readable
 * model. Returns null when the string does not match the expected grammar
 * (YEAR-SEASON-STEP, with optional NEGOTIATION-R<N>).
 */
export function parsePhase(
  phase: string,
  maxNegotiationRounds?: number,
): PhaseInfo | null {
  const match = /^(\d+)-([A-Z]+)-(.+)$/.exec(phase);
  if (!match) return null;
  const year = Number(match[1]);
  const season = match[2] as Season;
  if (season !== "SPRING" && season !== "FALL" && season !== "WINTER") {
    return null;
  }
  const rest = match[3];

  const neg = /^NEGOTIATION-R(\d+)$/.exec(rest);
  if (neg) {
    const round = Number(neg[1]);
    const roundText = maxNegotiationRounds
      ? `round ${round} of ${maxNegotiationRounds}`
      : `round ${round}`;
    return {
      year,
      season,
      step: "NEGOTIATION",
      round,
      maxRounds: maxNegotiationRounds ?? null,
      label: `${year} ${seasonName(season)} — Negotiation, ${roundText}`,
    };
  }

  const stepLabel = STEP_LABEL[rest] ?? rest;
  return {
    year,
    season,
    step: rest,
    round: null,
    maxRounds: null,
    label: `${year} ${seasonName(season)} — ${stepLabel}`,
  };
}

/** The most recent parseable phase in the frame stream (newest first). */
export function latestPhaseInfo(
  frames: Frame[],
  maxNegotiationRounds?: number,
): PhaseInfo | null {
  for (let i = frames.length - 1; i >= 0; i--) {
    const info = parsePhase(frames[i].phase, maxNegotiationRounds);
    if (info) return info;
  }
  return null;
}

// ---------------------------------------------------------------------------
// Season step sequence (for the orientation Steps control)
// ---------------------------------------------------------------------------

export type StepStatus = "completed" | "current" | "pending";

/**
 * The orientation steps for a season. For movement seasons the sequence is
 * Negotiate → Orders → Retreats (retreats appear only when units are dislodged).
 * For winter the season's only authoritative step is Adjustments: diary and
 * standings are downstream lambda phases that never advance a frame phase
 * token, so they are not surfaced as steps that would never light up.
 */
const SEASON_STAGES: Record<Season, { key: string; label: string }[]> = {
  SPRING: [
    { key: "NEGOTIATION", label: "Negotiate" },
    { key: "MOVEMENT", label: "Orders" },
    { key: "RETREAT", label: "Retreats" },
  ],
  FALL: [
    { key: "NEGOTIATION", label: "Negotiate" },
    { key: "MOVEMENT", label: "Orders" },
    { key: "RETREAT", label: "Retreats" },
  ],
  WINTER: [{ key: "ADJUSTMENT", label: "Adjustments" }],
};

const STATUS_TYPE: Record<StepStatus, "success" | "in-progress" | "not-started"> = {
  completed: "success",
  current: "in-progress",
  pending: "not-started",
};

export interface SeasonStep {
  key: string;
  label: string;
  status: StepStatus;
  /** Cloudscape StatusIndicator type for direct use in the Steps control. */
  statusType: "success" | "in-progress" | "not-started";
  /** Optional per-step detail line (e.g. the active negotiation round). */
  details?: string;
}

/**
 * The season's orientation steps with the current one highlighted.
 *
 * In the deployed frame schema the whole season (negotiation, orders, retreats)
 * is written under a single phase token such as `1901-SPRING-MOVEMENT`, so the
 * token alone cannot tell negotiation apart from orders. The UI passes
 * `inNegotiation` (true while the current season has no adjudicated orders
 * yet) so the bar starts on "Negotiate" and advances to "Orders" once the
 * season's orders have been submitted — the bar then tracks the season as
 * Negotiate → Orders → Retreats.
 *
 * When a phase token carries an explicit negotiation round
 * (`NEGOTIATION-R<N>`) the round is surfaced on the Negotiate step's details.
 */
export function buildSeasonSteps(
  phase: PhaseInfo,
  inNegotiation = false,
): SeasonStep[] {
  const stages = SEASON_STAGES[phase.season];
  let currentIndex = stages.findIndex((stage) => stage.key === phase.step);
  if (
    inNegotiation &&
    (phase.season === "SPRING" || phase.season === "FALL") &&
    (phase.step === "NEGOTIATION" || phase.step === "MOVEMENT")
  ) {
    currentIndex = stages.findIndex((stage) => stage.key === "NEGOTIATION");
  }
  return stages.map((stage, index) => {
    const status: StepStatus =
      currentIndex < 0
        ? "pending"
        : index < currentIndex
          ? "completed"
          : index === currentIndex
            ? "current"
            : "pending";
    const details =
      stage.key === "NEGOTIATION" &&
      phase.step === "NEGOTIATION" &&
      phase.round != null
        ? `Round ${phase.round}${
            phase.maxRounds != null ? ` of ${phase.maxRounds}` : ""
          }`
        : undefined;
    return { ...stage, status, statusType: STATUS_TYPE[status], details };
  });
}

/**
 * True while the season referenced by `phase` has negotiation activity but no
 * orders yet, including its opening board, diary, and narration. In the deployed
 * frame schema the whole season is written under a
 * single phase token (e.g. `1901-SPRING-MOVEMENT`), so this is what lets the
 * season-progress header tell "still negotiating" apart from "orders
 * submitted". Returns false when no negotiation has been observed (the bar
 * falls back to the phase token's own step).
 */
export function seasonInNegotiation(frames: Frame[], phase: PhaseInfo): boolean {
  const prefix = `${phase.year}-${phase.season}-`;
  const seasonFrames = frames.filter((frame) => frame.phase?.startsWith(prefix));
  const hasNegotiation = seasonFrames.some(
    (frame) =>
      frame.type === "MESSAGE" ||
      frame.type === "NEGOTIATION_READY" ||
      frame.type === "NEGOTIATION_PASS" ||
      frame.type === "BOARD_STATE" ||
      frame.type === "DIARY_ENTRY" ||
      frame.type === "NARRATION" ||
      frame.phase.includes("NEGOTIATION"),
  );
  const hasOrders = seasonFrames.some(
    (frame) =>
      frame.type === "ORDER_SUBMITTED" ||
      frame.type === "RESOLUTION",
  );
  return hasNegotiation && !hasOrders;
}

// ---------------------------------------------------------------------------
// Board / narration / resolution lookups
// ---------------------------------------------------------------------------

export interface BoardRef {
  board: BoardPayload;
  sequence: string;
  phase: string;
}

const SEASON_PHASE = /^\d{4}-/;

/**
 * Re-labels frames whose phase is not a game phase (the manual-abort frame is written with
 * "N/A") with the last real phase before them, so they join that turn instead of forming a
 * board-less turn of their own. Frames before any real phase are left unchanged.
 */
export function attachPhaselessFrames(frames: Frame[]): Frame[] {
  if (frames.every((frame) => SEASON_PHASE.test(frame.phase))) return frames;
  let lastPhase: string | undefined;
  return frames.map((frame) => {
    if (SEASON_PHASE.test(frame.phase)) {
      lastPhase = frame.phase;
      return frame;
    }
    return lastPhase ? { ...frame, phase: lastPhase } : frame;
  });
}

/**
 * The latest renderable board: the last `BOARD_STATE` frame whose payload is a
 * valid board. Never invents positions — returns null when no valid board has
 * been written yet (the UI shows an explicit "no board yet" state).
 */
export function latestBoard(frames: Frame[]): BoardRef | null {
  for (let i = frames.length - 1; i >= 0; i--) {
    const frame = frames[i];
    if (frame.type === "BOARD_STATE" && isBoardPayload(frame.payload)) {
      return {
        board: frame.payload as BoardPayload,
        sequence: frame.sequence,
        phase: frame.phase,
      };
    }
  }
  return null;
}

export interface NarrationRef {
  frame: Frame;
  phase: string;
}

/** The most recent narration frame (the "current briefing"), or null. */
export function latestNarration(frames: Frame[]): NarrationRef | null {
  for (let i = frames.length - 1; i >= 0; i--) {
    if (frames[i].type === "NARRATION") {
      return { frame: frames[i], phase: frames[i].phase };
    }
  }
  return null;
}

export interface ResolutionRef {
  frame: Frame;
  phase: string;
  /** The board the resolution resolved into, if one follows it. */
  boardAfter?: BoardRef;
}

/**
 * The most recent `RESOLUTION` frame, paired with the first valid board at or
 * after it (the orchestration writes the resolution and then the board). This
 * powers the "latest adjudication summary": the resolution explains *why* the
 * board changed, while the board itself is the only source of positions.
 */
export function latestResolution(frames: Frame[]): ResolutionRef | null {
  for (let i = frames.length - 1; i >= 0; i--) {
    if (frames[i].type !== "RESOLUTION") continue;
    let boardAfter: BoardRef | undefined;
    for (let j = i; j < frames.length; j++) {
      const f = frames[j];
      if (f.type === "BOARD_STATE" && isBoardPayload(f.payload)) {
        boardAfter = {
          board: f.payload as BoardPayload,
          sequence: f.sequence,
          phase: f.phase,
        };
        break;
      }
    }
    return { frame: frames[i], phase: frames[i].phase, boardAfter };
  }
  return null;
}

// ---------------------------------------------------------------------------
// Phase grouping (timeline)
// ---------------------------------------------------------------------------

export interface PhaseGroup {
  phase: string;
  label: string;
  frameCount: number;
  degraded: number;
  hasNarration: boolean;
  firstIndex: number;
  lastIndex: number;
  /** The last valid board seen within this phase, if any. */
  board?: BoardPayload;
}

/**
 * Group frames by their phase, preserving first-seen (chronological) order and
 * sequence order within a group. `maxNegotiationRounds` is only used to render
 * the "round N of M" label.
 */
export function groupByPhase(
  frames: Frame[],
  maxNegotiationRounds?: number,
): PhaseGroup[] {
  const order: string[] = [];
  const byPhase = new Map<string, PhaseGroup>();

  frames.forEach((frame, index) => {
    let group = byPhase.get(frame.phase);
    if (!group) {
      group = {
        phase: frame.phase,
        label: parsePhase(frame.phase, maxNegotiationRounds)?.label ?? frame.phase,
        frameCount: 0,
        degraded: 0,
        hasNarration: false,
        firstIndex: index,
        lastIndex: index,
      };
      byPhase.set(frame.phase, group);
      order.push(frame.phase);
    }
    group.frameCount += 1;
    group.lastIndex = index;
    if (frame.type === "DEGRADED_EVENT") group.degraded += 1;
    if (frame.type === "NARRATION") group.hasNarration = true;
    if (frame.type === "BOARD_STATE" && isBoardPayload(frame.payload)) {
      group.board = frame.payload as BoardPayload;
    }
  });

  return order.map((phase) => byPhase.get(phase) as PhaseGroup);
}
