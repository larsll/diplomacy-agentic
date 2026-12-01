import { beforeEach, describe, expect, it, vi } from "vitest";

import { UnauthorizedError, createGame, frameCursorAfter, getConfig, getFrames, listGames } from "./api";

// `redirectToLogin` is the seam under test: the fix redirects to the sign-in screen
// whenever the API rejects the session with a 401.
const { redirectToLogin } = vi.hoisted(() => ({ redirectToLogin: vi.fn() }));

vi.mock("./auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./auth")>();
  return { ...actual, redirectToLogin };
});

function mockFetch(status: number, body: unknown = {}): void {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: status >= 200 && status < 300,
      status,
      json: async () => body,
    }),
  );
}

describe("api 401 handling (issue 92)", () => {
  beforeEach(() => {
    redirectToLogin.mockClear();
    vi.unstubAllGlobals();
  });

  it("redirects to login and throws UnauthorizedError on a 401 response", async () => {
    mockFetch(401, { message: "Unauthorized" });

    await expect(getConfig()).rejects.toBeInstanceOf(UnauthorizedError);
    expect(redirectToLogin).toHaveBeenCalledTimes(1);
  });

  it("still redirects to login on a 401 with no JSON body", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 401,
        json: async () => {
          throw new Error("not json");
        },
      }),
    );

    await expect(getConfig()).rejects.toBeInstanceOf(UnauthorizedError);
    expect(redirectToLogin).toHaveBeenCalledTimes(1);
  });

  it("does not redirect on non-401 errors and surfaces the server message", async () => {
    mockFetch(500, { message: "internal problem" });

    await expect(getConfig()).rejects.toThrow("internal problem");
    expect(redirectToLogin).not.toHaveBeenCalled();
  });
});

function lastFetch(): { url: string; init: RequestInit } {
  const [url, init] = vi.mocked(fetch).mock.calls.at(-1) as [string, RequestInit];
  return { url, init };
}

describe("api requests", () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    sessionStorage.clear();
    mockFetch(200, { games: [], frames: [] });
  });

  it("drops empty filters but keeps a zero, and appends the cursor", async () => {
    await listGames({ status: "RUNNING", endReason: "", createdFrom: undefined, minTurns: 0 }, "next-1");

    expect(lastFetch().url).toBe("https://test.api.example.com/games?status=RUNNING&minTurns=0&cursor=next-1");
  });

  it("requests the bare collection when there are no filters or cursor", async () => {
    await listGames();

    expect(lastFetch().url).toBe("https://test.api.example.com/games");
  });

  it("URL-encodes the frames cursor", async () => {
    await getFrames("g-1", "a+b/c=");
    expect(lastFetch().url).toBe("https://test.api.example.com/games/g-1/frames?cursor=a%2Bb%2Fc%3D");

    await getFrames("g-1");
    expect(lastFetch().url).toBe("https://test.api.example.com/games/g-1/frames");
  });

  it("sends the cached id token as the authorization header, and the caller's headers with it", async () => {
    vi.stubEnv("VITE_COGNITO_DOMAIN", "example.auth.us-east-1.amazoncognito.com");
    vi.stubEnv("VITE_COGNITO_CLIENT_ID", "client");
    sessionStorage.setItem(
      "ai-diplomacy.auth",
      JSON.stringify({ idToken: "id-token-1", accessToken: "at", expiresAt: Date.now() + 60_000 }),
    );

    await createGame({ timing: { maxGameTurns: 3 } }, { debugTrace: true });

    const { url, init } = lastFetch();
    expect(url).toBe("https://test.api.example.com/games");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ timing: { maxGameTurns: 3 } });
    expect(init.headers).toMatchObject({
      "content-type": "application/json",
      authorization: "id-token-1",
    });
    expect((init.headers as Record<string, string>)["x-amzn-trace-id"]).toMatch(
      /^Root=1-[0-9a-f]{8}-[0-9a-f]{24};Sampled=1$/,
    );
  });

  it("sends no authorization header when auth is not configured", async () => {
    await getConfig();

    expect(lastFetch().init.headers).not.toHaveProperty("authorization");
  });
});

describe("frameCursorAfter", () => {
  // get_frames.py decodes the cursor with base64.urlsafe_b64decode and uses it as the DynamoDB
  // ExclusiveStartKey, so it must be url-safe, padded and name the frame's own key.
  const decode = (cursor: string): unknown =>
    JSON.parse(Buffer.from(cursor.replace(/-/g, "+").replace(/_/g, "/"), "base64").toString());

  it("encodes the key of the frame to resume after", () => {
    const cursor = frameCursorAfter("game-1", "00000012");

    expect(decode(cursor)).toEqual({ PK: "GAME#game-1", SK: "FRAME#00000012" });
  });

  // Standard base64 of these keys contains '+' and '/' respectively.
  it.each([
    ["g>>", "+"],
    ["g??", "/"],
  ])("replaces %s's unsafe %s character with its url-safe form", (gameId, unsafe) => {
    const cursor = frameCursorAfter(gameId, "00000012");

    expect(cursor).not.toContain(unsafe);
    expect(cursor).toMatch(/^[A-Za-z0-9_=-]+$/);
    expect(decode(cursor)).toEqual({ PK: `GAME#${gameId}`, SK: "FRAME#00000012" });
  });

  it("keeps the padding that urlsafe_b64decode requires", () => {
    // Standard base64 of this key ends in '='.
    const cursor = frameCursorAfter("x>y?z", "00000012");

    expect(cursor).toMatch(/=$/);
    expect(cursor.length % 4).toBe(0);
    expect(decode(cursor)).toEqual({ PK: "GAME#x>y?z", SK: "FRAME#00000012" });
  });
});

