import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getShowcaseGames, getShowcaseStats, type ShowcaseGame, type ShowcaseStats } from "../api";
import Showcase from "./Showcase";

const navigate = vi.fn();

vi.mock("react-router-dom", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-router-dom")>();
  return { ...actual, useNavigate: () => navigate };
});

vi.mock("../api", async (importOriginal) => ({
  ...await importOriginal<typeof import("../api")>(),
  getShowcaseGames: vi.fn(),
  getShowcaseStats: vi.fn(),
}));

vi.mock("../components/showcaseResults", () => ({
  default: ({ gameCount }: { gameCount: number }) => <div data-testid="results">results for {gameCount} games</div>,
}));

function game(overrides: Partial<ShowcaseGame> = {}): ShowcaseGame {
  return {
    number: 1,
    gameId: "g-1",
    status: "COMPLETED",
    endReason: "TURN_LIMIT",
    winners: [],
    turnCount: 24,
    createdAt: "2026-09-01T00:00:00Z",
    endedAt: "2026-09-02T00:00:00Z",
    models: { FRANCE: "Model A", ENGLAND: "Model B" },
    ...overrides,
  };
}

const STATS = {} as ShowcaseStats;

describe("Showcase", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(getShowcaseStats).mockResolvedValue(STATS);
  });

  // RTL's auto-cleanup only registers when vitest `globals` is on, so unmount explicitly.
  afterEach(cleanup);

  it("shows the loading state until the games arrive", async () => {
    let resolveGames: (games: ShowcaseGame[]) => void = () => undefined;
    vi.mocked(getShowcaseGames).mockReturnValue(new Promise((resolve) => (resolveGames = resolve)));

    render(<Showcase />);

    expect(screen.getByText("Loading games")).toBeInTheDocument();
    expect(screen.queryByText("Game 1")).not.toBeInTheDocument();

    resolveGames([game()]);

    expect(await screen.findByText("Game 1")).toBeInTheDocument();
    expect(screen.queryByText("Loading games")).not.toBeInTheDocument();
  });

  it("describes each game's outcome, length and models", async () => {
    vi.mocked(getShowcaseGames).mockResolvedValue([
      game({ number: 1, gameId: "g-1", winners: ["FRANCE", "ENGLAND"], endReason: "SOLO_VICTORY", turnCount: 31 }),
      game({ number: 2, gameId: "g-2", winners: [], endReason: "TURN_LIMIT", turnCount: null, models: { ITALY: "Model C" } }),
      game({ number: 3, gameId: "g-3", winners: [], endReason: "SOMETHING_NEW" }),
    ]);

    render(<Showcase />);

    expect(await screen.findByText("France, England - Solo victory")).toBeInTheDocument();
    expect(screen.getByText("31 turns")).toBeInTheDocument();
    expect(screen.getByText("No winner - Turn limit reached")).toBeInTheDocument();
    // An unknown turn count is a dash, never "null turns".
    expect(screen.getByText("-")).toBeInTheDocument();
    expect(screen.queryByText(/null/)).not.toBeInTheDocument();
    // An end reason without a label is shown as it is.
    expect(screen.getByText("No winner - SOMETHING_NEW")).toBeInTheDocument();
    expect(screen.getByText("Italy: Model C")).toBeInTheDocument();
    expect(screen.getAllByText("France: Model A")).toHaveLength(2);
  });

  it("opens the replay with client-side navigation", async () => {
    vi.mocked(getShowcaseGames).mockResolvedValue([game({ number: 7, gameId: "g-77" })]);

    render(<Showcase />);
    await userEvent.click(await screen.findByRole("link", { name: "Game 7" }));

    expect(navigate).toHaveBeenCalledWith("/games/g-77");
  });

  it("shows the results tables with the number of games once the statistics arrive", async () => {
    vi.mocked(getShowcaseGames).mockResolvedValue([game({ gameId: "g-1" }), game({ number: 2, gameId: "g-2" })]);

    render(<Showcase />);

    expect(await screen.findByTestId("results")).toHaveTextContent("results for 2 games");
  });

  it("keeps the games usable when the statistics are missing", async () => {
    vi.mocked(getShowcaseGames).mockResolvedValue([game()]);
    vi.mocked(getShowcaseStats).mockRejectedValue(new Error("stats.json not found"));

    render(<Showcase />);

    expect(await screen.findByText("Game 1")).toBeInTheDocument();
    await waitFor(() => expect(getShowcaseStats).toHaveBeenCalled());
    expect(screen.queryByTestId("results")).not.toBeInTheDocument();
    expect(screen.queryByText(/stats.json not found/)).not.toBeInTheDocument();
  });

  it("shows the empty list as an empty page, without results", async () => {
    vi.mocked(getShowcaseGames).mockResolvedValue([]);

    render(<Showcase />);

    await waitFor(() => expect(screen.queryByText("Loading games")).not.toBeInTheDocument());
    expect(screen.queryByText(/^Game \d+$/)).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "AI Diplomacy" })).toBeInTheDocument();
  });

  it("shows the failure instead of the page when the games cannot be loaded", async () => {
    vi.mocked(getShowcaseGames).mockRejectedValue(new Error("index.json: 404"));

    render(<Showcase />);

    expect(await screen.findByText("index.json: 404")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "AI Diplomacy" })).not.toBeInTheDocument();
  });

  it("falls back to a generic message for a failure that is not an Error", async () => {
    vi.mocked(getShowcaseGames).mockRejectedValue("boom");

    render(<Showcase />);

    expect(await screen.findByText("Unable to load the games.")).toBeInTheDocument();
  });
});
