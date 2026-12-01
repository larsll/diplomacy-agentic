/**
 * Minimal Cognito Hosted UI client: OAuth2 Authorization Code + PKCE, no SDK dependency
 * (per PLAN.md §9 — "Hosted UI is less code"). Tokens live in sessionStorage only.
 */

const SESSION_KEY = "ai-diplomacy.auth";
const VERIFIER_KEY = "ai-diplomacy.pkce-verifier";

export interface AuthSession {
  idToken: string;
  accessToken: string;
  refreshToken?: string;
  expiresAt: number;
  email?: string;
}

interface CognitoConfig {
  domain: string;
  clientId: string;
  redirectUri: string;
}

// Static showcase builds (VITE_STATIC_DATA=1) have no backend, hence no sign-in.
export const STATIC_DATA = import.meta.env.VITE_STATIC_DATA === "1";

// Leaving VITE_COGNITO_* unset targets scripts/local_api_server.py, which has no authorizer.
function isAuthDisabled(): boolean {
  return STATIC_DATA || !import.meta.env.VITE_COGNITO_DOMAIN || !import.meta.env.VITE_COGNITO_CLIENT_ID;
}

function config(): CognitoConfig {
  const domain = import.meta.env.VITE_COGNITO_DOMAIN;
  const clientId = import.meta.env.VITE_COGNITO_CLIENT_ID;
  if (!domain || !clientId) {
    throw new Error("VITE_COGNITO_DOMAIN and VITE_COGNITO_CLIENT_ID must be configured.");
  }
  return { domain, clientId, redirectUri: window.location.origin };
}

function loadStoredSession(): AuthSession | null {
  const raw = sessionStorage.getItem(SESSION_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as AuthSession;
  } catch {
    return null;
  }
}

function loadSession(): AuthSession | null {
  const session = loadStoredSession();
  return session && session.expiresAt > Date.now() ? session : null;
}

function saveSession(session: AuthSession): void {
  sessionStorage.setItem(SESSION_KEY, JSON.stringify(session));
}

function base64UrlEncode(buffer: ArrayBuffer): string {
  return btoa(String.fromCharCode(...new Uint8Array(buffer)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

async function generatePkcePair(): Promise<{ verifier: string; challenge: string }> {
  const verifierBytes = crypto.getRandomValues(new Uint8Array(32));
  const verifier = base64UrlEncode(verifierBytes.buffer);
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return { verifier, challenge: base64UrlEncode(digest) };
}

async function redirectToHostedUi(): Promise<void> {
  const { domain, clientId, redirectUri } = config();
  const { verifier, challenge } = await generatePkcePair();
  sessionStorage.setItem(VERIFIER_KEY, verifier);
  const params = new URLSearchParams({
    client_id: clientId,
    response_type: "code",
    scope: "openid email",
    redirect_uri: redirectUri,
    code_challenge: challenge,
    code_challenge_method: "S256",
  });
  window.location.assign(`https://${domain}/oauth2/authorize?${params.toString()}`);
}

async function exchangeCodeForTokens(code: string): Promise<AuthSession> {
  const { domain, clientId, redirectUri } = config();
  const verifier = sessionStorage.getItem(VERIFIER_KEY);
  if (!verifier) throw new Error("Missing PKCE verifier; restart sign-in.");
  const body = new URLSearchParams({
    grant_type: "authorization_code",
    client_id: clientId,
    code,
    redirect_uri: redirectUri,
    code_verifier: verifier,
  });
  const response = await fetch(`https://${domain}/oauth2/token`, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: body.toString(),
  });
  if (!response.ok) throw new Error(`Token exchange failed: ${response.status}`);
  const tokens = await response.json();
  sessionStorage.removeItem(VERIFIER_KEY);
  return {
    idToken: tokens.id_token,
    accessToken: tokens.access_token,
    refreshToken: tokens.refresh_token,
    expiresAt: Date.now() + tokens.expires_in * 1000,
  };
}

// Cognito's refresh grant returns fresh id/access tokens but not a new refresh token.
async function refreshTokens(refreshToken: string): Promise<AuthSession | null> {
  const { domain, clientId } = config();
  const response = await fetch(`https://${domain}/oauth2/token`, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "refresh_token",
      client_id: clientId,
      refresh_token: refreshToken,
    }).toString(),
  }).catch(() => null);
  if (!response?.ok) return null;
  const tokens = await response.json();
  return {
    idToken: tokens.id_token,
    accessToken: tokens.access_token,
    refreshToken,
    expiresAt: Date.now() + tokens.expires_in * 1000,
  };
}

/**
 * Renews an expired session with the stored refresh token, falling back to the Hosted UI sign-in
 * when there is none or it no longer works. Resolves true when a fresh session is stored; when it
 * redirects, the promise never resolves.
 */
export async function renewSession(): Promise<boolean> {
  if (isAuthDisabled()) return true;
  const refreshToken = loadStoredSession()?.refreshToken;
  const renewed = refreshToken ? await refreshTokens(refreshToken) : null;
  if (renewed) {
    saveSession(renewed);
    return true;
  }
  await redirectToLogin();
  return new Promise(() => {});
}

/** Ensures a valid session exists, redirecting to Hosted UI or completing the code exchange. */
export async function ensureAuthenticated(): Promise<AuthSession> {
  if (isAuthDisabled()) return { idToken: "", accessToken: "", expiresAt: Infinity };

  const existing = loadSession();
  if (existing) return existing;

  const refreshToken = loadStoredSession()?.refreshToken;
  if (refreshToken) {
    const renewed = await refreshTokens(refreshToken);
    if (renewed) {
      saveSession(renewed);
      return renewed;
    }
    sessionStorage.removeItem(SESSION_KEY);
  }

  const code = new URLSearchParams(window.location.search).get("code");
  if (code) {
    // The code is single-use: drop it from the URL even when the exchange fails (a stale or
    // replayed code), so a reload starts a fresh sign-in instead of failing the same way.
    try {
      const session = await exchangeCodeForTokens(code);
      saveSession(session);
      return session;
    } finally {
      window.history.replaceState({}, "", window.location.pathname);
    }
  }

  await redirectToHostedUi();
  return new Promise(() => {}); // navigation away is imminent; never resolves
}

export function getIdToken(): string | null {
  if (isAuthDisabled()) return null;
  return loadSession()?.idToken ?? null;
}

// Cognito group names, mirroring the server-side matrix in lib/api/authz.py.
const CREATOR_GROUP = "GameCreators";
const VIEWER_GROUP = "GameViewers";

export type UserRole = "creator" | "viewer" | "none";

function idTokenGroups(idToken: string): string[] {
  try {
    const payload = idToken.split(".")[1];
    if (!payload) return [];
    const base64 = payload.replace(/-/g, "+").replace(/_/g, "/");
    const claims = JSON.parse(atob(base64)) as { "cognito:groups"?: string[] };
    return claims["cognito:groups"] ?? [];
  } catch {
    return [];
  }
}

/**
 * The caller's role, derived from the `cognito:groups` claim on the idToken. Mirrors the
 * server-side matrix in lib/api/authz.py: `GameCreators` -> creator (create/abort/delete +
 * read); only `GameViewers` -> viewer (read-only); authenticated with neither group -> none
 * (denied). Returns null when there is no usable token.
 *
 * Used only to hide UI controls and guard routes; the API remains the authoritative check.
 * When auth is disabled (local dev against scripts/local_api_server.py) the caller is a
 * creator, matching the local fake user's group.
 */
export function getUserRole(): UserRole | null {
  if (STATIC_DATA) return "viewer";
  if (isAuthDisabled()) return "creator";
  const idToken = loadSession()?.idToken;
  if (!idToken) return null;
  const groups = idTokenGroups(idToken);
  if (groups.includes(CREATOR_GROUP)) return "creator";
  if (groups.includes(VIEWER_GROUP)) return "viewer";
  return "none";
}

export function signOut(): void {
  if (isAuthDisabled()) return;
  const { domain, clientId, redirectUri } = config();
  sessionStorage.removeItem(SESSION_KEY);
  const params = new URLSearchParams({ client_id: clientId, logout_uri: redirectUri });
  window.location.assign(`https://${domain}/logout?${params.toString()}`);
}

/**
 * Redirect to the Cognito Hosted UI sign-in screen, discarding the local session.
 * Used when the API reports the session as no longer valid (a 401), which happens when a
 * user is logged out elsewhere, on another tab, or their session is revoked server-side —
 * cases the locally cached token may not yet reflect.
 */
export async function redirectToLogin(): Promise<void> {
  if (isAuthDisabled()) return;
  sessionStorage.removeItem(SESSION_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);
  await redirectToHostedUi();
}
