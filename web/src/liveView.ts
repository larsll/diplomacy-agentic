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

import type { Frame } from "./api";
import { isBoardPayload } from "./components/replayMapSvg";
import type { BoardPayload } from "./components/replayMapSvg";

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
  /** A short, human-readable label, e.g. "1901 Spring — Negotiation, round 2 of 3". */
  label: string;
}

function seasonName(season: Season): string {
  return season.charAt(0) + season.slice(1).toLowerCase();
}

const STEP_LABEL: Record<string, string> = {
  NEGOTIATION: "Negotiation",
  MOVEMENT: "Orders",
  RETREAT: "Retreats",
  ADJUSTMENT: "Adjustments",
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
      label: `${year} ${seasonName(season)} — Negotiation, ${roundText}`,
    };
  }

  const stepLabel = STEP_LABEL[rest] ?? rest;
  return {
    year,
    season,
    step: rest,
    round: null,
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

export interface SeasonStep {
  key: string;
  label: string;
  status: StepStatus;
  /** Cloudscape StatusIndicator type for direct use in the Steps control. */
  statusType: "success" | "in-progress" | "not-started";
}

/**
 * The orientation steps for a season, matching the approved design's phase
 * model. For movement seasons the sequence is Negotiate → Orders → Retreats
 * (retreats appear only when units are dislodged). For winter it is
 * Adjustments → Diary → Standings. The "current" step is whichever one matches
 * the authoritative phase token; diary/standings are downstream milestones that
 * the phase machine does not advance a token for (winter resolves straight into
 * the next spring), so they read as "pending" until the season completes.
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
  WINTER: [
    { key: "ADJUSTMENT", label: "Adjustments" },
    { key: "DIARY", label: "Diary" },
    { key: "STANDINGS", label: "Standings" },
  ],
};

const STATUS_TYPE: Record<StepStatus, "success" | "in-progress" | "not-started"> = {
  completed: "success",
  current: "in-progress",
  pending: "not-started",
};

export function buildSeasonSteps(phase: PhaseInfo): SeasonStep[] {
  const stages = SEASON_STAGES[phase.season];
  const currentIndex = stages.findIndex((stage) => stage.key === phase.step);
  return stages.map((stage, index) => {
    const status: StepStatus =
      currentIndex < 0
        ? "pending"
        : index < currentIndex
          ? "completed"
          : index === currentIndex
            ? "current"
            : "pending";
    return { ...stage, status, statusType: STATUS_TYPE[status] };
  });
}

// ---------------------------------------------------------------------------
// Board / narration / resolution lookups
// ---------------------------------------------------------------------------

export interface BoardRef {
  board: BoardPayload;
  sequence: string;
  phase: string;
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
