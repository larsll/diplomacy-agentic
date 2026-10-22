import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getUserRole, redirectToLogin } from "./auth";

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

  it("is a no-op when auth is not configured", () => {
    vi.unstubAllEnvs();
    vi.stubEnv("VITE_COGNITO_DOMAIN", "");
    vi.stubEnv("VITE_COGNITO_CLIENT_ID", "");

    sessionStorage.setItem("ai-diplomacy.auth", "{}");

    void redirectToLogin();

    expect(assignedUrls).toHaveLength(0);
    // Session is preserved because there is nothing to sign in against.
    expect(sessionStorage.getItem("ai-diplomacy.auth")).not.toBeNull();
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
