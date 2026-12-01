import createWrapper from "@cloudscape-design/components/test-utils/dom";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { deleteGame, listGames, type GameSummary } from "../api";
import GamesList from "./GamesList";

const navigate = vi.fn();

vi.mock("react-router-dom", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-router-dom")>();
  return { ...actual, useNavigate: () => navigate };
});

vi.mock("../api", async (importOriginal) => ({
  ...await importOriginal<typeof import("../api")>(),
  listGames: vi.fn(),
  deleteGame: vi.fn(),
}));

function game(overrides: Partial<GameSummary> = {}): GameSummary {
  return {
    gameId: "g-1",
    status: "COMPLETED",
    createdAt: "2026-09-01T00:00:00Z",
    createdBy: "alice",
    totalSpendUsd: 1.5,
    ...overrides,
  };
}

describe("GamesList", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    navigate.mockClear();
  });

  it("renders loaded games with their status and spend", async () => {
    vi.mocked(listGames).mockResolvedValue({
      games: [
        game({ gameId: "g-1", status: "COMPLETED", totalSpendUsd: 1.5 }),
        game({ gameId: "g-2", status: "FAILED", totalSpendUsd: 0 }),
      ],
      nextCursor: undefined,
    });

    render(<GamesList />);

    expect(await screen.findByText("g-1")).toBeInTheDocument();
    expect(screen.getByText("g-2")).toBeInTheDocument();
    expect(screen.getAllByText("COMPLETED").length).toBeGreaterThan(0);
    expect(screen.getByText("$1.50")).toBeInTheDocument();
  });

  it("shows the empty state when there are no games", async () => {
    vi.mocked(listGames).mockResolvedValue({ games: [], nextCursor: undefined });

    render(<GamesList />);

    expect(await screen.findByText(/No games yet/)).toBeInTheDocument();
  });

  it("surfaces a fetch failure", async () => {
    vi.mocked(listGames).mockRejectedValueOnce(new Error("Could not load games"));

    render(<GamesList />);

    expect(await screen.findByText(/Could not load games/)).toBeInTheDocument();
  });

  it("navigates to the game detail when a game link is followed", async () => {
    vi.mocked(listGames).mockResolvedValue({
      games: [game({ gameId: "g-42" })],
      nextCursor: undefined,
    });

    render(<GamesList />);
    const link = await screen.findByText("g-42");

    await userEvent.click(link);

    expect(navigate).toHaveBeenCalledWith("/games/g-42");
  });

  it("enables deletion once a row is selected and removes the game on confirm", async () => {
    vi.mocked(listGames).mockResolvedValue({
      games: [game({ gameId: "g-9" })],
      nextCursor: undefined,
    });
    vi.mocked(deleteGame).mockResolvedValue({ gameId: "g-9", deleted: true });

    const { container } = render(<GamesList />);
    await screen.findByText("g-9");

    // The Delete action is the only real <button> in the tree (row selection is a checkbox).
    const deleteButton = container.querySelector("button")!;
    expect(deleteButton.disabled).toBe(true);

    // Toggle selection for the first (and only) data row via the table's selection area.
    const rowSelection = createWrapper(container).findTable()!.findRowSelectionArea(1)!;
    await userEvent.click(rowSelection.getElement() as HTMLElement);

    expect(deleteButton.disabled).toBe(false);

    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    await userEvent.click(deleteButton);

    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("g-9"));
    expect(deleteGame).toHaveBeenCalledWith("g-9");
    await waitFor(() => expect(screen.queryByText("g-9")).not.toBeInTheDocument());
    expect(createWrapper(container).findTable()!.findRows()).toHaveLength(0);
    vi.restoreAllMocks();
  });

  it("keeps the row and shows the error when a deletion fails", async () => {
    vi.mocked(listGames).mockResolvedValue({
      games: [game({ gameId: "g-11" }), game({ gameId: "g-12" })],
      nextCursor: undefined,
    });
    vi.mocked(deleteGame).mockRejectedValue(new Error("Forbidden"));

    const { container } = render(<GamesList />);
    await screen.findByText("g-11");
    const table = createWrapper(container).findTable()!;
    const rowOf = (id: string) =>
      table.findRows().findIndex((row) => row.getElement().textContent?.includes(id)) + 1;
    await userEvent.click(table.findRowSelectionArea(rowOf("g-11"))!.getElement() as HTMLElement);

    vi.spyOn(window, "confirm").mockReturnValue(true);
    await userEvent.click(container.querySelector("button")!);

    expect(await screen.findByText("Forbidden")).toBeInTheDocument();
    expect(screen.getByText("g-11")).toBeInTheDocument();
    expect(screen.getByText("g-12")).toBeInTheDocument();
    vi.restoreAllMocks();
  });

  it("follows every page cursor and accumulates the rows", async () => {
    vi.mocked(listGames)
      .mockResolvedValueOnce({ games: [game({ gameId: "p1-a" })], nextCursor: "c1" })
      .mockResolvedValueOnce({ games: [game({ gameId: "p2-a" })], nextCursor: "c2" })
      .mockResolvedValueOnce({ games: [game({ gameId: "p3-a" })], nextCursor: undefined });

    render(<GamesList />);

    expect(await screen.findByText("p3-a")).toBeInTheDocument();
    expect(screen.getByText("p1-a")).toBeInTheDocument();
    expect(screen.getByText("p2-a")).toBeInTheDocument();
    expect(vi.mocked(listGames).mock.calls).toEqual([
      [undefined, undefined],
      [undefined, "c1"],
      [undefined, "c2"],
    ]);
  });

  it("shows the first page and the error when a later page fails", async () => {
    vi.mocked(listGames)
      .mockResolvedValueOnce({ games: [game({ gameId: "p1-a" })], nextCursor: "c1" })
      .mockRejectedValueOnce(new Error("Throttled"));

    const { container } = render(<GamesList />);

    expect(await screen.findByText("Throttled")).toBeInTheDocument();
    const rows = createWrapper(container).findTable()!.findRows();
    expect(rows).toHaveLength(1);
    expect(rows[0].getElement().textContent).toContain("p1-a");
  });

  it("does not delete when the confirmation is dismissed", async () => {
    vi.mocked(listGames).mockResolvedValue({
      games: [game({ gameId: "g-10" })],
      nextCursor: undefined,
    });

    const { container } = render(<GamesList />);
    await screen.findByText("g-10");

    const rowSelection = createWrapper(container).findTable()!.findRowSelectionArea(1)!;
    await userEvent.click(rowSelection.getElement() as HTMLElement);

    vi.spyOn(window, "confirm").mockReturnValue(false);
    await userEvent.click(container.querySelector("button")!);
    vi.restoreAllMocks();

    expect(deleteGame).not.toHaveBeenCalled();
    expect(screen.getByText("g-10")).toBeInTheDocument();
  });
});
