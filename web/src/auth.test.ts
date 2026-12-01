import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  ensureAuthenticated,
  getIdToken,
  getUserRole,
  redirectToLogin,
  renewSession,
  signOut,
} from "./auth";

const DOMAIN = "example.auth.us-east-1.amazoncognito.com";
const CLIENT_ID = "test-client-id";

describe("redirectToLogin (issue 92)", () => {
  const assignedUrls: string[] = [];
  const realLocation = window.location;

  beforeEach(() => {
    sessionStorage.clear();
    vi.stubEnv("VITE_COGNITO_DOMAIN", DOMAIN);
    vi.stubEnv("VITE_COGNITO_CLIENT_ID", CLIENT_ID);
    // jsdom throws "not implemented" for window.location.assign; swap in a mock so we can
    // assert on the redirect target. Restored in afterEach.
    assignedUrls.length = 0;
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { ...realLocation, assign: (url: string) => assignedUrls.push(url) },
    });
    // crypto.subtle.digest is used by generatePkcePair; provide a deterministic stand-in.
    vi.stubGlobal("crypto", {
      getRandomValues: (arr: Uint8Array) => arr,
      subtle: { digest: async () => new ArrayBuffer(32) },
    });
  });

  afterEach(() => {
    Object.defineProperty(window, "location", { configurable: true, value: realLocation });
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    sessionStorage.clear();
  });

  it("is a no-op when auth is not configured", async () => {
    vi.unstubAllEnvs();
    vi.stubEnv("VITE_COGNITO_DOMAIN", "");
    vi.stubEnv("VITE_COGNITO_CLIENT_ID", "");

    sessionStorage.setItem("ai-diplomacy.auth", "{}");

    await redirectToLogin();

    expect(assignedUrls).toHaveLength(0);
    // Session is preserved because there is nothing to sign in against.
    expect(sessionStorage.getItem("ai-diplomacy.auth")).toBe("{}");
  });

  it("clears the cached session and PKCE verifier, then redirects to the Hosted UI authorize endpoint", async () => {
    sessionStorage.setItem("ai-diplomacy.auth", '{"idToken":"x","accessToken":"y","expiresAt":99999999999999}');
    sessionStorage.setItem("ai-diplomacy.pkce-verifier", "old-verifier");

    await redirectToLogin();

    // The stale cached session is discarded...
    expect(sessionStorage.getItem("ai-diplomacy.auth")).toBeNull();
    // ...and a fresh PKCE verifier is in place for the upcoming code exchange
    // (the old one from the previous attempt is gone).
    const verifier = sessionStorage.getItem("ai-diplomacy.pkce-verifier");
    expect(verifier).not.toBeNull();
    expect(verifier).not.toBe("old-verifier");
    expect(assignedUrls).toHaveLength(1);
    const url = new URL(assignedUrls[0]);
    expect(url.origin).toBe(`https://${DOMAIN}`);
    expect(url.pathname).toBe("/oauth2/authorize");
    expect(url.searchParams.get("response_type")).toBe("code");
    expect(url.searchParams.get("client_id")).toBe(CLIENT_ID);
    expect(url.searchParams.get("code_challenge_method")).toBe("S256");
  });
});

describe("getUserRole (issue 118)", () => {
  const SESSION_KEY = "ai-diplomacy.auth";

  function fakeIdToken(groups: string[] | undefined): string {
    // Build a structurally-valid (header.payload.signature) JWT whose payload carries
    // the cognito:groups claim. Signature is intentionally blank — auth.ts only decodes
    // the payload and does not verify the signature (API Gateway does that).
    const header = btoa(JSON.stringify({ alg: "none", typ: "JWT" }));
    const payload = btoa(JSON.stringify({ "cognito:groups": groups, sub: "user-1" }));
    return `${header}.${payload.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")}.sig`;
  }

  function seedSession(idToken: string | null): void {
    if (idToken === null) sessionStorage.removeItem(SESSION_KEY);
    else
      sessionStorage.setItem(
        SESSION_KEY,
        JSON.stringify({ idToken, accessToken: "at", expiresAt: Date.now() + 60_000 })
      );
  }

  beforeEach(() => {
    sessionStorage.clear();
    vi.stubEnv("VITE_COGNITO_DOMAIN", DOMAIN);
    vi.stubEnv("VITE_COGNITO_CLIENT_ID", CLIENT_ID);
  });

  afterEach(() => {
    sessionStorage.clear();
    vi.unstubAllEnvs();
  });

  it("returns creator when GameCreators is present, even alongside GameViewers", () => {
    seedSession(fakeIdToken(["GameCreators", "GameViewers"]));
    expect(getUserRole()).toBe("creator");
  });

  it("returns viewer when only GameViewers is present", () => {
    seedSession(fakeIdToken(["GameViewers"]));
    expect(getUserRole()).toBe("viewer");
  });

  it("returns none when the token carries a group we do not recognise", () => {
    seedSession(fakeIdToken(["OtherGroup"]));
    expect(getUserRole()).toBe("none");
  });

  it("returns none when the token carries no groups claim", () => {
    seedSession(fakeIdToken(undefined));
    expect(getUserRole()).toBe("none");
  });

  it("returns null when there is no cached session", () => {
    seedSession(null);
    expect(getUserRole()).toBeNull();
  });

  it("returns none when the idToken is malformed (treated as authenticated-but-unrecognised)", () => {
    // A non-JWT string: idTokenGroups() swallows the parse error and yields [].
    // The role then resolves to "none" per the matrix, but the token itself is not
    // a usable session.
    sessionStorage.setItem(
      SESSION_KEY,
      JSON.stringify({ idToken: "not-a-jwt", accessToken: "at", expiresAt: Date.now() + 60_000 })
    );
    expect(getUserRole()).toBe("none");
  });

  it("returns creator in local dev (auth disabled) — matches the fake local user", () => {
    vi.unstubAllEnvs();
    vi.stubEnv("VITE_COGNITO_DOMAIN", "");
    vi.stubEnv("VITE_COGNITO_CLIENT_ID", "");
    expect(getUserRole()).toBe("creator");
  });
});

describe("sessions: ensureAuthenticated, expiry and signOut", () => {
  const SESSION_KEY = "ai-diplomacy.auth";
  const VERIFIER_KEY = "ai-diplomacy.pkce-verifier";
  const NOW = new Date("2026-09-01T00:00:00Z").getTime();
  const realLocation = window.location;
  const assigned: string[] = [];

  function stubLocation(search: string): void {
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { ...realLocation, search, pathname: "/games", assign: (url: string) => assigned.push(url) },
    });
  }

  function saveSession(expiresAt: number, refreshToken?: string): void {
    sessionStorage.setItem(
      SESSION_KEY,
      JSON.stringify({ idToken: "id-1", accessToken: "at-1", expiresAt, refreshToken }),
    );
  }

  function tokenResponse(ok: boolean, status = 200): Response {
    return {
      ok,
      status,
      json: async () => ({ id_token: "id-2", access_token: "at-2", refresh_token: "rt-2", expires_in: 3600 }),
    } as Response;
  }

  beforeEach(() => {
    sessionStorage.clear();
    assigned.length = 0;
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOW);
    vi.stubEnv("VITE_COGNITO_DOMAIN", DOMAIN);
    vi.stubEnv("VITE_COGNITO_CLIENT_ID", CLIENT_ID);
    stubLocation("");
    vi.stubGlobal("crypto", {
      getRandomValues: (arr: Uint8Array) => arr,
      subtle: { digest: async () => new ArrayBuffer(32) },
    });
  });

  afterEach(() => {
    Object.defineProperty(window, "location", { configurable: true, value: realLocation });
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
    sessionStorage.clear();
  });

  it("returns an unexpired cached session without any network call or redirect", async () => {
    saveSession(NOW + 60_000);
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await expect(ensureAuthenticated()).resolves.toMatchObject({ idToken: "id-1", accessToken: "at-1" });

    expect(fetchMock).not.toHaveBeenCalled();
    expect(assigned).toHaveLength(0);
    expect(getIdToken()).toBe("id-1");
  });

  it("treats an expired session as signed out and sends the user to the Hosted UI", async () => {
    saveSession(NOW - 1);

    expect(getIdToken()).toBeNull();
    expect(getUserRole()).toBeNull();
    void ensureAuthenticated();
    await vi.waitFor(() => expect(assigned).toHaveLength(1));

    expect(new URL(assigned[0]).pathname).toBe("/oauth2/authorize");
  });

  it("renews an expired session with its refresh token instead of signing in again", async () => {
    saveSession(NOW - 1, "rt-1");
    const fetchMock = vi.fn().mockResolvedValue(tokenResponse(true));
    vi.stubGlobal("fetch", fetchMock);

    await expect(ensureAuthenticated()).resolves.toMatchObject({
      idToken: "id-2",
      refreshToken: "rt-1",
      expiresAt: NOW + 3600 * 1000,
    });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(`https://${DOMAIN}/oauth2/token`);
    expect(Object.fromEntries(new URLSearchParams(init.body as string))).toEqual({
      grant_type: "refresh_token",
      client_id: CLIENT_ID,
      refresh_token: "rt-1",
    });
    expect(getIdToken()).toBe("id-2");
    expect(assigned).toHaveLength(0);
  });

  it("signs in again when the refresh token is rejected", async () => {
    saveSession(NOW - 1, "rt-1");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(tokenResponse(false, 400)));

    void ensureAuthenticated();
    await vi.waitFor(() => expect(assigned).toHaveLength(1));

    expect(new URL(assigned[0]).pathname).toBe("/oauth2/authorize");
    expect(getIdToken()).toBeNull();
  });

  describe("renewSession", () => {
    it("stores a fresh session so the role is available again", async () => {
      saveSession(NOW - 1, "rt-1");
      expect(getUserRole()).toBeNull();
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(tokenResponse(true)));

      await expect(renewSession()).resolves.toBe(true);

      expect(getIdToken()).toBe("id-2");
      expect(assigned).toHaveLength(0);
    });

    it("redirects to sign-in when there is no refresh token", async () => {
      saveSession(NOW - 1);
      const fetchMock = vi.fn();
      vi.stubGlobal("fetch", fetchMock);

      void renewSession();
      await vi.waitFor(() => expect(assigned).toHaveLength(1));

      expect(fetchMock).not.toHaveBeenCalled();
      expect(new URL(assigned[0]).pathname).toBe("/oauth2/authorize");
    });
  });

  it("is disabled without Cognito configuration: no token and no redirect", async () => {
    vi.stubEnv("VITE_COGNITO_DOMAIN", "");
    vi.stubEnv("VITE_COGNITO_CLIENT_ID", "");

    await expect(ensureAuthenticated()).resolves.toMatchObject({ idToken: "", expiresAt: Infinity });

    expect(getIdToken()).toBeNull();
    expect(assigned).toHaveLength(0);
  });

  it("exchanges the authorization code, stores the session and strips the code from the URL", async () => {
    stubLocation("?code=abc");
    sessionStorage.setItem(VERIFIER_KEY, "verifier-1");
    const fetchMock = vi.fn().mockResolvedValue(tokenResponse(true));
    vi.stubGlobal("fetch", fetchMock);
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});

    const session = await ensureAuthenticated();

    expect(session).toEqual({
      idToken: "id-2",
      accessToken: "at-2",
      refreshToken: "rt-2",
      expiresAt: NOW + 3600 * 1000,
    });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(`https://${DOMAIN}/oauth2/token`);
    expect(init.method).toBe("POST");
    const body = new URLSearchParams(init.body as string);
    expect(Object.fromEntries(body)).toEqual({
      grant_type: "authorization_code",
      client_id: CLIENT_ID,
      code: "abc",
      redirect_uri: window.location.origin,
      code_verifier: "verifier-1",
    });
    expect(sessionStorage.getItem(VERIFIER_KEY)).toBeNull();
    expect(getIdToken()).toBe("id-2");
    expect(replaceState).toHaveBeenCalledWith({}, "", "/games");
    expect(assigned).toHaveLength(0);
  });

  it("rejects without storing a session when the token endpoint refuses the code", async () => {
    stubLocation("?code=abc");
    sessionStorage.setItem(VERIFIER_KEY, "verifier-1");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(tokenResponse(false, 400)));

    await expect(ensureAuthenticated()).rejects.toThrow("Token exchange failed: 400");

    expect(sessionStorage.getItem(SESSION_KEY)).toBeNull();
    expect(getIdToken()).toBeNull();
  });

  it("drops a stale code from the URL even when the exchange fails, so a reload signs in afresh", async () => {
    stubLocation("?code=stale");
    sessionStorage.setItem(VERIFIER_KEY, "verifier-1");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(tokenResponse(false, 400)));
    const replaceState = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});

    await expect(ensureAuthenticated()).rejects.toThrow("Token exchange failed: 400");

    expect(replaceState).toHaveBeenCalledWith({}, "", "/games");
  });

  it("refuses to exchange a code when the PKCE verifier is missing", async () => {
    stubLocation("?code=abc");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await expect(ensureAuthenticated()).rejects.toThrow("Missing PKCE verifier");

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("signOut discards the session and redirects to the Cognito logout endpoint", () => {
    saveSession(NOW + 60_000);

    signOut();

    expect(sessionStorage.getItem(SESSION_KEY)).toBeNull();
    expect(assigned).toHaveLength(1);
    const url = new URL(assigned[0]);
    expect(url.origin).toBe(`https://${DOMAIN}`);
    expect(url.pathname).toBe("/logout");
    expect(url.searchParams.get("client_id")).toBe(CLIENT_ID);
    expect(url.searchParams.get("logout_uri")).toBe(window.location.origin);
  });

  it("signOut does nothing when auth is disabled", () => {
    vi.stubEnv("VITE_COGNITO_DOMAIN", "");
    saveSession(NOW + 60_000);

    signOut();

    expect(sessionStorage.getItem(SESSION_KEY)).not.toBeNull();
    expect(assigned).toHaveLength(0);
  });
});
