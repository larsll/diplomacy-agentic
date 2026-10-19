import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { redirectToLogin } from "./auth";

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
