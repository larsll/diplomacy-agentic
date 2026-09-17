import { getIdToken } from "./auth";

export interface PowerSelection {
  provider: string;
  modelId: string;
  promptOverride: string | null;
}

export interface GameConfig {
  map: "standard";
  powers: Record<string, PowerSelection>;
  timing: {
    maxNegotiationRounds: number;
    maxMessagesPerAgentPerRound: number;
    orderRetryLimit: number;
    modelCallTimeoutSeconds: number;
    negotiateOnRetreatsAndBuilds: boolean;
    maxGameTurns: number;
  };
  budget: { maxSpendUsd: number };
  promptVersion: string;
}

export interface ModelCatalogEntry {
  provider: string;
  modelId: string;
  displayName: string;
  inputPricePer1k: number;
  outputPricePer1k: number;
}

export interface GameSummary {
  gameId: string;
  status: string;
  createdAt: string;
  createdBy: string;
  totalSpendUsd: number;
}

// Mirrors api/step_functions.py's execution-status -> stored-status mapping
// (SUCCEEDED -> COMPLETED, FAILED/TIMED_OUT -> FAILED, ABORTED -> ABORTED, plus RUNNING).
export const GAME_STATUS_INDICATOR_TYPE: Record<string, "success" | "error" | "in-progress" | "stopped"> = {
  RUNNING: "in-progress",
  COMPLETED: "success",
  ABORTED: "stopped",
  FAILED: "error",
};

export interface SpendBucket {
  invocations: number;
  inputTokens: number;
  outputTokens: number;
  cacheReadInputTokens: number;
  cacheWriteInputTokens: number;
  costUsd: number;
}

export interface SpendBreakdown {
  byPower: Record<string, SpendBucket>;
  byPhase: Record<string, SpendBucket>;
  total: SpendBucket;
}

export interface GameDetail extends GameSummary {
  resolvedConfig: GameConfig;
  spendBreakdown: SpendBreakdown;
}

export interface Frame {
  sequence: string;
  type: string;
  phase: string;
  timestamp: string;
  payload: Record<string, unknown>;
}

export interface CostEstimate {
  minimum: number;
  maximum: number;
}

// Strip any trailing slash so `${BASE_URL}${path}` never doubles up (e.g. CDK's RestApi.url
// always ends with "/").
const BASE_URL = (import.meta.env.VITE_API_BASE_URL as string)?.replace(/\/+$/, "");

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (!BASE_URL) throw new Error("VITE_API_BASE_URL must be configured.");
  const token = getIdToken();
  const response = await fetch(`${BASE_URL}${path}`, {
    ...init,
    headers: {
      "content-type": "application/json",
      ...(token ? { authorization: token } : {}),
      ...init.headers,
    },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(body.message ?? `Request to ${path} failed with ${response.status}`);
  }
  return body as T;
}

export function getConfig(): Promise<{ defaultConfig: GameConfig; modelCatalog: ModelCatalogEntry[] }> {
  return request("/config");
}

export interface GameConfigOverride {
  timing?: Partial<GameConfig["timing"]>;
  budget?: Partial<GameConfig["budget"]>;
  powers?: Record<string, Partial<PowerSelection>>;
}

export function createGame(
  override: GameConfigOverride
): Promise<{ gameId: string; status: string; costEstimateUsd: CostEstimate; warning?: string }> {
  return request("/games", { method: "POST", body: JSON.stringify(override) });
}

export function listGames(cursor?: string): Promise<{ games: GameSummary[]; nextCursor?: string }> {
  const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
  return request(`/games${query}`);
}

export function getGame(gameId: string): Promise<GameDetail> {
  return request(`/games/${gameId}`);
}

export function getFrames(gameId: string, cursor?: string): Promise<{ frames: Frame[]; nextCursor?: string }> {
  const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
  return request(`/games/${gameId}/frames${query}`);
}

// Builds a `getFrames` cursor pointing just past a known frame sequence, without a round trip,
// so callers can poll for only the frames written since the last one they saw.
export function frameCursorAfter(gameId: string, sequence: string): string {
  const key = JSON.stringify({ PK: `GAME#${gameId}`, SK: `FRAME#${sequence}` });
  return btoa(key).replace(/\+/g, "-").replace(/\//g, "_");
}


export function abortGame(gameId: string): Promise<{ gameId: string; status: string }> {
  return request(`/games/${gameId}/abort`, { method: "POST" });
}
