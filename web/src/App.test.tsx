import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { useSplitPanel } from "./splitPanelContext";

const auth = vi.hoisted(() => ({
  staticData: false,
  role: "creator" as "creator" | "viewer" | "none" | null,
  ensureAuthenticated: vi.fn(),
  renewSession: vi.fn(),
  redirectToLogin: vi.fn(),
  signOut: vi.fn(),
  replayThrows: false,
  replayNavigation: false,
}));

vi.mock("./auth", () => ({
  get STATIC_DATA() {
    return auth.staticData;
  },
  getUserRole: () => auth.role,
  ensureAuthenticated: auth.ensureAuthenticated,
  renewSession: auth.renewSession,
  redirectToLogin: auth.redirectToLogin,
  signOut: auth.signOut,
}));

vi.mock("./pages/NewGame", () => ({ default: () => <div>page:new-game</div> }));
vi.mock("./pages/GamesList", () => ({ default: () => <div>page:games-list</div> }));
vi.mock("./pages/Scoreboard", () => ({ default: () => <div>page:scoreboard</div> }));
vi.mock("./pages/Showcase", () => ({ default: () => <div>page:showcase</div> }));
vi.mock("./pages/Replay", () => ({
  default: function ReplayPage() {
    const { setNavigationContent } = useSplitPanel();
    useEffect(() => {
      if (!auth.replayNavigation) return;
      setNavigationContent({ header: "Turns", body: <div>nav:turn-list</div> });
      return () => setNavigationContent(null);
    }, [setNavigationContent]);
    if (auth.replayThrows) throw new Error("replay exploded");
    return <div>page:replay</div>;
  },
}));

function openAt(path: string, { hash = false } = {}) {
  window.history.pushState({}, "", hash ? `/#${path}` : path);
}

async function renderApp() {
  render(<App />);
  await waitFor(() => expect(screen.queryByRole("progressbar")).not.toBeInTheDocument());
}

describe("App", () => {
  beforeEach(() => {
    auth.staticData = false;
    auth.role = "creator";
    auth.replayThrows = false;
    auth.replayNavigation = false;
    auth.signOut.mockReset();
    auth.renewSession.mockReset().mockReturnValue(new Promise(() => undefined));
    auth.redirectToLogin.mockReset();
    auth.ensureAuthenticated.mockReset().mockResolvedValue({});
    openAt("/");
  });

  // RTL's auto-cleanup only registers when vitest `globals` is on, so unmount explicitly.
  afterEach(cleanup);

  describe("authentication bootstrap", () => {
    it("shows only a spinner until the session is established", async () => {
      let resolveAuth: (value: unknown) => void = () => undefined;
      auth.ensureAuthenticated.mockReturnValue(new Promise((resolve) => (resolveAuth = resolve)));

      render(<App />);

      expect(screen.queryByText("AI Diplomacy")).not.toBeInTheDocument();
      expect(screen.queryByText("page:new-game")).not.toBeInTheDocument();

      resolveAuth({});

      expect(await screen.findByText("page:new-game")).toBeInTheDocument();
    });
  });

  describe("sign-in failure", () => {
    it("shows the error and lets the user sign in again", async () => {
      auth.ensureAuthenticated.mockRejectedValue(new Error("Missing PKCE verifier; restart sign-in."));
      render(<App />);

      expect(await screen.findByText("Missing PKCE verifier; restart sign-in.")).toBeInTheDocument();
      expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole("button", { name: "Sign in again" }));

      expect(auth.redirectToLogin).toHaveBeenCalledTimes(1);
    });
  });

  describe("role gating on the home route", () => {
    it("gives creators the new-game form", async () => {
      auth.role = "creator";
      await renderApp();

      expect(await screen.findByText("page:new-game")).toBeInTheDocument();
    });

    it("sends viewers to the games list", async () => {
      auth.role = "viewer";
      await renderApp();

      expect(await screen.findByText("page:games-list")).toBeInTheDocument();
      expect(window.location.pathname).toBe("/games");
      expect(screen.queryByText("page:new-game")).not.toBeInTheDocument();
    });

    it("shows access denied for a user without a game group", async () => {
      auth.role = "none";
      await renderApp();

      expect(await screen.findByText("Access denied")).toBeInTheDocument();
      expect(screen.queryByText("page:new-game")).not.toBeInTheDocument();
      expect(screen.queryByText("page:games-list")).not.toBeInTheDocument();
      expect(auth.renewSession).not.toHaveBeenCalled();
    });

    it("renews an expired session instead of showing access denied", async () => {
      auth.role = null;
      auth.renewSession.mockImplementation(async () => {
        auth.role = "creator";
        return true;
      });
      render(<App />);

      expect(await screen.findByText("page:new-game")).toBeInTheDocument();
      expect(auth.renewSession).toHaveBeenCalledTimes(1);
      expect(screen.queryByText("Access denied")).not.toBeInTheDocument();
    });

    it("never shows access denied while an expired session is being renewed", async () => {
      auth.role = null;
      render(<App />);

      await waitFor(() => expect(auth.renewSession).toHaveBeenCalled());
      expect(screen.queryByText("Access denied")).not.toBeInTheDocument();
    });
  });

  describe("navigation", () => {
    it("offers creators both New game and Games", async () => {
      auth.role = "creator";
      await renderApp();

      expect((await screen.findAllByRole("link", { name: "New game", hidden: true }))[0]).toBeInTheDocument();
      expect(screen.getAllByRole("link", { name: "Games", hidden: true })[0]).toBeInTheDocument();
    });

    it("does not offer viewers the New game link", async () => {
      auth.role = "viewer";
      await renderApp();

      expect((await screen.findAllByRole("link", { name: "Games", hidden: true }))[0]).toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "New game", hidden: true })).not.toBeInTheDocument();
    });

    it("follows top-bar links without a page load", async () => {
      auth.role = "creator";
      await renderApp();

      await userEvent.click((await screen.findAllByRole("link", { name: "Games", hidden: true }))[0]);

      expect(await screen.findByText("page:games-list")).toBeInTheDocument();
      expect(window.location.pathname).toBe("/games");
    });

    it.each([
      ["/games/g-1", "page:replay"],
      ["/games/g-1/scoreboard", "page:scoreboard"],
    ])("routes %s", async (path, page) => {
      openAt(path);
      await renderApp();

      expect(await screen.findByText(page)).toBeInTheDocument();
    });

    describe("page navigation content", () => {
      afterEach(() => vi.unstubAllGlobals());

      function stubViewport(wide: boolean) {
        vi.stubGlobal("matchMedia", (query: string) => ({
          matches: wide,
          media: query,
          addListener: vi.fn(),
          removeListener: vi.fn(),
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
        }));
      }

      it("shows content published by the page and opens the panel on wide screens", async () => {
        stubViewport(true);
        auth.replayNavigation = true;
        openAt("/games/g-1");
        await renderApp();

        expect((await screen.findByText("nav:turn-list")).closest("nav")).toHaveAttribute("aria-hidden", "false");
      });

      it("leaves the panel closed on narrow screens", async () => {
        stubViewport(false);
        auth.replayNavigation = true;
        openAt("/games/g-1");
        await renderApp();

        await screen.findByText("page:replay");
        expect(screen.getByText("nav:turn-list").closest("nav")).toHaveAttribute("aria-hidden", "true");
      });
    });

    it("redirects unknown routes home", async () => {
      openAt("/nope/at/all");
      await renderApp();

      expect(await screen.findByText("page:new-game")).toBeInTheDocument();
      expect(window.location.pathname).toBe("/");
    });
  });

  describe("sign out", () => {
    it("calls signOut from the top bar", async () => {
      await renderApp();

      const buttons = await screen.findAllByRole("button", { name: "Sign out", hidden: true });
      await userEvent.click(buttons[0]);

      expect(auth.signOut).toHaveBeenCalledTimes(1);
    });
  });

  describe("static showcase mode", () => {
    beforeEach(() => {
      auth.staticData = true;
      auth.role = null;
      openAt("/");
    });

    it("serves the showcase at the root, with no sign-out and no top-bar links", async () => {
      await renderApp();

      expect(await screen.findByText("page:showcase")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Sign out", hidden: true })).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "Games", hidden: true })).not.toBeInTheDocument();
    });

    it("uses hash routes so static hosting needs no rewrites", async () => {
      openAt("/games/g-1", { hash: true });
      await renderApp();

      expect(await screen.findByText("page:replay")).toBeInTheDocument();
    });

    it("sends the games list back to the showcase", async () => {
      openAt("/games", { hash: true });
      await renderApp();

      expect(await screen.findByText("page:showcase")).toBeInTheDocument();
      expect(screen.queryByText("page:games-list")).not.toBeInTheDocument();
    });
  });

  describe("route error boundary", () => {
    it("replaces a crashing page with a reload prompt", async () => {
      const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
      const reload = vi.fn();
      const original = window.location;
      Object.defineProperty(window, "location", {
        configurable: true,
        value: { ...original, reload, pathname: "/games/g-1", search: "", hash: "" },
      });
      try {
        auth.replayThrows = true;
        openAt("/games/g-1");
        await renderApp();

        const alert = await screen.findByRole("alert");
        expect(alert).toHaveTextContent("Unable to load this page");
        expect(screen.queryByText("page:replay")).not.toBeInTheDocument();

        await userEvent.click(screen.getByRole("button", { name: "Reload page" }));
        expect(reload).toHaveBeenCalledTimes(1);
      } finally {
        Object.defineProperty(window, "location", { configurable: true, value: original });
        consoleError.mockRestore();
      }
    });

    it("recovers when the user navigates away from the crashed page", async () => {
      const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
      try {
        auth.replayThrows = true;
        openAt("/games/g-1");
        await renderApp();
        expect(await screen.findByRole("alert")).toBeInTheDocument();

        // A game page collapses the side menu, so leave through the title in the top bar.
        const titles = screen.getAllByRole("link", { name: "AI Diplomacy", hidden: true });
        await userEvent.click(titles[titles.length - 1]);

        expect(await screen.findByText("page:new-game")).toBeInTheDocument();
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      } finally {
        consoleError.mockRestore();
      }
    });
  });
});
