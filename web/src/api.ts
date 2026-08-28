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

const BASE_URL = import.meta.env.VITE_API_BASE_URL as string;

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

export function abortGame(gameId: string): Promise<{ gameId: string; status: string }> {
  return request(`/games/${gameId}/abort`, { method: "POST" });
}
