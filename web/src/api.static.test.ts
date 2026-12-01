import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// STATIC_DATA is read once when ./auth is first imported, so each test stubs the build flag and
// imports a fresh copy of the API client. Kept apart from api.test.ts, which mocks ./auth.
type Api = typeof import("./api");

async function staticApi(): Promise<Api> {
  vi.resetModules();
  vi.stubEnv("VITE_STATIC_DATA", "1");
  return import("./api");
}

function mockFetch(status: number): void {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({ ok: status === 200, status, json: async () => ({ ok: true }) }),
  );
}

describe("static showcase routing", () => {
  beforeEach(() => mockFetch(200));

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it.each([
    ["getGame", (api: Api) => api.getGame("g-1"), "/data/games/g-1/game.json"],
    ["getFrames", (api: Api) => api.getFrames("g-1"), "/data/games/g-1/frames.json"],
    ["getFrames with a cursor", (api: Api) => api.getFrames("g-1", "c-1"), "/data/games/g-1/frames.json"],
    ["getConfig", (api: Api) => api.getConfig(), "/data/config.json"],
  ])("%s reads the exported JSON file", async (_name, call, url) => {
    const api = await staticApi();

    await call(api);

    expect(vi.mocked(fetch)).toHaveBeenCalledExactlyOnceWith(url);
  });

  it("rejects requests the static export cannot serve, without a network call", async () => {
    const api = await staticApi();

    await expect(api.listGames()).rejects.toThrow("/games is not available in the static showcase.");
    await expect(api.abortGame("g-1")).rejects.toThrow("not available in the static showcase");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("reports the file and status when the export is missing", async () => {
    const api = await staticApi();
    mockFetch(404);

    await expect(api.getGame("g-1")).rejects.toThrow("Could not load games/g-1/game.json (404).");
  });
});
