import { getIdToken, redirectToLogin } from "./auth";

/** Raised when the API reports the session as unauthorized (HTTP 401). */
export class UnauthorizedError extends Error {
  constructor() {
    super("Your session has expired or you have been signed out.");
    this.name = "UnauthorizedError";
  }
}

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
    maxGameTurns: number;
    // Absent on games created before the immobilized-power abort rule existed.
    maxImmobilizedSeasons?: number;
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
  cacheReadPricePer1k?: number;
  cacheWritePricePer1k?: number;
}

const PROVIDER_LABELS: Record<string, string> = {
  "bedrock-runtime": "Bedrock Runtime",
  "bedrock-mantle": "Bedrock Mantle",
};

export function modelLabel(entry: Pick<ModelCatalogEntry, "displayName" | "provider">): string {
  return `${entry.displayName} - ${PROVIDER_LABELS[entry.provider] ?? entry.provider}`;
}

export interface GameStats {
  frameCount: number;
  turnCount: number;
  endReason: string;
  winners?: string[];
  endedAt: string;
}

export interface GameSummary {
  gameId: string;
  status: string;
  createdAt: string;
  createdBy: string;
  totalSpendUsd: number;
  stats?: GameStats;
}

// Mirrors api/step_functions.py's execution-status -> stored-status mapping
// (SUCCEEDED -> COMPLETED, FAILED/TIMED_OUT -> FAILED, ABORTED -> ABORTED, plus
// RUNNING and HUNG; BUDGET_STOPPED is set by the budget watchdog).
export const GAME_STATUS_INDICATOR_TYPE: Record<string, "success" | "error" | "in-progress" | "stopped"> = {
  RUNNING: "in-progress",
  COMPLETED: "success",
  ABORTED: "stopped",
  BUDGET_STOPPED: "stopped",
  FAILED: "error",
  HUNG: "error",
};

export interface GameDetail extends GameSummary {
  resolvedConfig: GameConfig;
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
    if (response.status === 401) {
      // The session is no longer valid (logged out, revoked, or expired server-side).
      // Redirect to the Hosted UI sign-in screen rather than surfacing "Unauthorized" in the UI.
      void redirectToLogin();
      throw new UnauthorizedError();
    }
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

function debugTraceHeader(): string {
  const epochHex = Math.floor(Date.now() / 1000).toString(16).padStart(8, "0");
  const identifier = crypto.randomUUID().replaceAll("-", "").slice(0, 24);
  return `Root=1-${epochHex}-${identifier};Sampled=1`;
}

export function createGame(
  override: GameConfigOverride,
  options: { debugTrace?: boolean } = {},
): Promise<{ gameId: string; status: string; costEstimateUsd: CostEstimate; warning?: string }> {
  return request("/games", {
    method: "POST",
    body: JSON.stringify(override),
    headers: options.debugTrace ? { "x-amzn-trace-id": debugTraceHeader() } : undefined,
  });
}

export interface GameFilters {
  status?: string;
  endReason?: string;
  createdFrom?: string;
  createdTo?: string;
  minTurns?: number;
  maxTurns?: number;
  minFrames?: number;
  minSpendUsd?: number;
  maxSpendUsd?: number;
}

export function listGames(
  filters?: GameFilters,
  cursor?: string,
): Promise<{ games: GameSummary[]; nextCursor?: string }> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters ?? {})) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  if (cursor) params.set("cursor", cursor);
  const query = params.toString() ? `?${params.toString()}` : "";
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

export function deleteGame(gameId: string): Promise<{ gameId: string; deleted: boolean }> {
  return request(`/games/${gameId}`, { method: "DELETE" });
}
