import { STATIC_DATA, getIdToken, redirectToLogin } from "./auth";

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
  additionalInstructions?: string | null;
  /** Stored by games created before `additionalInstructions` replaced it; read-only. */
  promptOverride?: string | null;
  memoryWindowYears?: number;
  reasoningLevel?: string;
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
  /** Retained for historical games but unavailable for new games. */
  deprecated?: boolean;
  reasoning?: {
    label: string;
    default: string;
    levels: { id: string; label: string; additionalParams: Record<string, unknown> }[];
  };
  /** Absent means metered. Subscription entries carry no price fields. */
  billing?: "metered" | "subscription";
  inputPricePer1k?: number;
  outputPricePer1k?: number;
  cacheReadPricePer1k?: number;
  cacheWritePricePer1k?: number;
}

/** Non-sensitive provider status from `GET /config`. */
export interface ProviderStatus {
  provider: string;
  label: string;
  external: boolean;
  enabled: boolean;
}

export interface ConfigResponse {
  defaultConfig: GameConfig;
  modelCatalog: ModelCatalogEntry[];
  /** Absent on older APIs: every catalog provider is then treated as enabled. */
  providers?: ProviderStatus[];
}

/** A model identity. `provider` is absent only on legacy records that stored `modelId` alone. */
export interface ModelRef {
  provider?: string;
  modelId: string;
}

const FALLBACK_PROVIDER_LABELS: Record<string, string> = {
  "bedrock-runtime": "Bedrock Runtime",
  "bedrock-mantle": "Bedrock Mantle",
  "ollama-cloud": "Ollama Cloud",
  huggingface: "Hugging Face",
};

export function providerLabel(provider: string, providers?: ProviderStatus[]): string {
  return (
    providers?.find((candidate) => candidate.provider === provider)?.label ??
    FALLBACK_PROVIDER_LABELS[provider] ??
    provider
  );
}

/** A model's identity is the (provider, modelId) pair; a modelId alone may repeat across providers. */
export function modelKey(provider: string, modelId: string): string {
  return `${provider}::${modelId}`;
}

/**
 * Resolve a model reference against the catalog. With a provider the match is exact on the pair.
 * Legacy records carry only `modelId`; they resolve only when exactly one entry has that id.
 */
export function findCatalogEntry(
  catalog: ModelCatalogEntry[],
  ref: ModelRef,
): ModelCatalogEntry | undefined {
  if (ref.provider) {
    return catalog.find(
      (entry) => entry.provider === ref.provider && entry.modelId === ref.modelId,
    );
  }
  const matches = catalog.filter((entry) => entry.modelId === ref.modelId);
  return matches.length === 1 ? matches[0] : undefined;
}

export function modelLabel(
  entry: Pick<ModelCatalogEntry, "displayName" | "provider">,
  providers?: ProviderStatus[],
): string {
  return `${entry.displayName} - ${providerLabel(entry.provider, providers)}`;
}

export function reasoningLabel(entry: ModelCatalogEntry | undefined, level: string): string {
  return entry?.reasoning?.levels.find((candidate) => candidate.id === level)?.label ?? level;
}

/** Catalog label for a model reference, or the raw model id when it cannot be resolved safely. */
export function resolveModelLabel(
  catalog: ModelCatalogEntry[],
  ref: ModelRef,
  providers?: ProviderStatus[],
): string {
  const entry = findCatalogEntry(catalog, ref);
  return entry ? modelLabel(entry, providers) : ref.modelId;
}

/** Whether the entry is billed per token with known prices (the only case a USD cost can be computed). */
export function hasMeteredPricing(
  entry: ModelCatalogEntry | undefined,
): entry is ModelCatalogEntry & { inputPricePer1k: number; outputPricePer1k: number } {
  return (
    entry !== undefined &&
    entry.billing !== "subscription" &&
    typeof entry.inputPricePer1k === "number" &&
    typeof entry.outputPricePer1k === "number"
  );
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

// Static builds read the JSON written by scripts/export_showcase_data.py; the page URL never
// changes (hash routing), so a relative path resolves from any route.
async function staticRequest<T>(path: string): Promise<T> {
  const frames = /^\/games\/([^/?]+)\/frames/.exec(path);
  const game = /^\/games\/([^/?]+)$/.exec(path);
  const file = frames
    ? `games/${frames[1]}/frames.json`
    : game
      ? `games/${game[1]}/game.json`
      : path === "/config"
        ? "config.json"
        : null;
  if (!file) throw new Error(`${path} is not available in the static showcase.`);
  const response = await fetch(`${import.meta.env.BASE_URL}data/${file}`);
  if (!response.ok) throw new Error(`Could not load ${file} (${response.status}).`);
  return (await response.json()) as T;
}

export interface ShowcaseGame {
  number: number;
  gameId: string;
  status: string;
  endReason: string;
  winners: string[];
  turnCount: number | null;
  createdAt: string;
  endedAt: string;
  /** Model display name per power. */
  models: Record<string, string>;
}

export async function getShowcaseGames(): Promise<ShowcaseGame[]> {
  const response = await fetch(`${import.meta.env.BASE_URL}data/index.json`);
  if (!response.ok) throw new Error(`Could not load the game index (${response.status}).`);
  return ((await response.json()) as { games: ShowcaseGame[] }).games;
}

/** [succeeded, total] */
type MoveCount = [number, number];

export interface ShowcaseModelStats {
  provider: string;
  modelId: string;
  displayName: string;
  scored: boolean;
  seats: number;
  meanHts: number;
  minHts: number;
  maxHts: number;
  costUsd: number;
  costPerSeatUsd: number;
  eliminated: number;
  degradedQuality: number;
  orders: number;
  simpleShare: number;
  mediumShare: number;
  highShare: number;
  offensiveShare: number;
  defensiveShare: number;
  moves: { low: MoveCount; medium: MoveCount; high: MoveCount; all: MoveCount };
  seatResults: { game: number; power: string; finalSupplyCenters: number; hts: number; winner: boolean }[];
}

export interface ShowcaseStats {
  models: ShowcaseModelStats[];
  powerBaselines: Record<string, number>;
  finalSupplyCenters: {
    game: number;
    powers: Record<string, { finalSupplyCenters: number; winner: boolean; model: string }>;
  }[];
}

export async function getShowcaseStats(): Promise<ShowcaseStats> {
  const response = await fetch(`${import.meta.env.BASE_URL}data/stats.json`);
  if (!response.ok) throw new Error(`Could not load the model statistics (${response.status}).`);
  return (await response.json()) as ShowcaseStats;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (STATIC_DATA) return staticRequest<T>(path);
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

export function getConfig(): Promise<ConfigResponse> {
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
