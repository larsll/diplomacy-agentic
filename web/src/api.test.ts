import { beforeEach, describe, expect, it, vi } from "vitest";

import { UnauthorizedError, getConfig } from "./api";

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
