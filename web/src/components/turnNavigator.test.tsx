import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import TurnNavigator from "./turnNavigator";
import { groupTurnsByYear, turnLabel, type NavigatorTurn } from "./turnNavigatorHelpers";

function turn(phase: string, overrides: Partial<NavigatorTurn> = {}): NavigatorTurn {
  return { phase, degraded: 0, eliminated: false, gameEnd: false, failed: false, ...overrides };
}

const TURNS = [
  turn("1901-SPRING-MOVEMENT"),
  turn("1901-FALL-MOVEMENT", { degraded: 2 }),
  turn("1901-WINTER-ADJUSTMENT", { failed: true }),
  turn("1902-SPRING-MOVEMENT"),
  turn("1902-FALL-RETREAT", { gameEnd: true }),
];

describe("turn grouping", () => {
  it("groups consecutive turns by year in play order", () => {
    const groups = groupTurnsByYear(TURNS);
    expect(groups.map((group) => [group.label, group.turns.length])).toEqual([
      ["1901", 3],
      ["1902", 2],
    ]);
  });

  it("drops the year from the label and falls back to the raw phase", () => {
    expect(turnLabel("1901-FALL-MOVEMENT")).toBe("Fall — Movement");
    expect(turnLabel("1901-WINTER-ADJUSTMENT")).toBe("Winter — Adjustment");
    expect(turnLabel("SETUP")).toBe("SETUP");
  });
});

describe("TurnNavigator", () => {
  afterEach(cleanup);

  it("opens only the selected turn's year and summarizes notable events on collapsed years", () => {
    render(<TurnNavigator turns={TURNS} selectedPhase="1902-FALL-RETREAT" onSelectPhase={vi.fn()} />);
    expect(screen.getByText("Fall — Retreat")).toBeInTheDocument();
    expect(screen.queryByText("Winter — Adjustment")).not.toBeInTheDocument();
    expect(screen.getByRole("img", { name: "2 degraded" })).toBeInTheDocument();
  });

  it("shows elimination and game end as short badges with accessible names", () => {
    render(
      <TurnNavigator
        turns={[turn("1901-SPRING-MOVEMENT", { eliminated: true, gameEnd: true })]}
        selectedPhase="1901-SPRING-MOVEMENT"
        onSelectPhase={vi.fn()}
      />,
    );
    expect(screen.getByRole("img", { name: "Elimination" })).toHaveTextContent("X");
    expect(screen.getByRole("img", { name: "Game end" })).toHaveTextContent("E");
  });

  it("selects a turn and steps with the previous/next buttons", async () => {
    const user = userEvent.setup();
    const onSelectPhase = vi.fn();
    render(<TurnNavigator turns={TURNS} selectedPhase="1902-SPRING-MOVEMENT" onSelectPhase={onSelectPhase} />);

    await user.click(screen.getByText("Fall — Retreat"));
    expect(onSelectPhase).toHaveBeenLastCalledWith("1902-FALL-RETREAT");
    await user.click(screen.getByRole("button", { name: "Previous turn" }));
    expect(onSelectPhase).toHaveBeenLastCalledWith("1901-WINTER-ADJUSTMENT");
    await user.click(screen.getByRole("button", { name: "Next turn" }));
    expect(onSelectPhase).toHaveBeenLastCalledWith("1902-FALL-RETREAT");
  });

  it("offers tab stepping only when asked, and disables a direction with nowhere to go", async () => {
    const user = userEvent.setup();
    const next = vi.fn();
    const { rerender } = render(
      <TurnNavigator turns={TURNS} selectedPhase="1901-SPRING-MOVEMENT" onSelectPhase={vi.fn()} />,
    );
    expect(screen.queryByRole("button", { name: "Next tab" })).not.toBeInTheDocument();

    rerender(
      <TurnNavigator
        turns={TURNS}
        selectedPhase="1901-SPRING-MOVEMENT"
        onSelectPhase={vi.fn()}
        detailStep={{ previous: null, next }}
      />,
    );
    expect(screen.getByRole("button", { name: "Previous tab" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Next tab" }));
    expect(next).toHaveBeenCalledTimes(1);
  });

  it("shows the degraded summary beside a collapsed year and can expand and collapse all years", async () => {
    const user = userEvent.setup();
    render(<TurnNavigator turns={TURNS} selectedPhase="1902-SPRING-MOVEMENT" onSelectPhase={vi.fn()} />);
    expect(screen.queryByText("Winter — Adjustment")).not.toBeInTheDocument();
    expect(screen.getAllByRole("img", { name: "2 degraded" })).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Expand all years" }));
    expect(screen.getByText("Winter — Adjustment")).toBeInTheDocument();
    // The count now sits on the 1901 fall turn instead of on the year.
    expect(screen.getAllByRole("img", { name: "2 degraded" })).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Collapse all years" }));
    expect(screen.queryByText("Winter — Adjustment")).not.toBeInTheDocument();
    expect(screen.getAllByRole("img", { name: "2 degraded" })).toHaveLength(1);
  });

  it("jumps to the first turn of a year when its label is clicked, and opens it", async () => {
    const user = userEvent.setup();
    const onSelectPhase = vi.fn();
    render(<TurnNavigator turns={TURNS} selectedPhase="1902-SPRING-MOVEMENT" onSelectPhase={onSelectPhase} />);
    expect(screen.queryByText("Winter — Adjustment")).not.toBeInTheDocument();

    await user.click(screen.getByText("1901"));
    expect(onSelectPhase).toHaveBeenCalledWith("1901-SPRING-MOVEMENT");
    expect(screen.getByText("Winter — Adjustment")).toBeInTheDocument();
  });

  it("disables stepping past the first and last turn", () => {
    const { rerender } = render(
      <TurnNavigator turns={TURNS} selectedPhase="1901-SPRING-MOVEMENT" onSelectPhase={vi.fn()} />,
    );
    expect(screen.getByRole("button", { name: "Previous turn" })).toBeDisabled();
    rerender(<TurnNavigator turns={TURNS} selectedPhase="1902-FALL-RETREAT" onSelectPhase={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Next turn" })).toBeDisabled();
  });

  it("marks turns as succeeded, warned when degraded, failed when aborted, and in progress while frames still load", () => {
    const count = (container: HTMLElement, variant: string) =>
      container.querySelectorAll(`[class*="variant-${variant}"]`).length;
    const { container, rerender } = render(
      <TurnNavigator turns={TURNS} selectedPhase="1901-SPRING-MOVEMENT" onSelectPhase={vi.fn()} />,
    );
    expect(count(container, "success")).toBe(1);
    expect(count(container, "warning")).toBe(1);
    expect(count(container, "error")).toBe(1);
    rerender(
      <TurnNavigator turns={TURNS} selectedPhase="1902-SPRING-MOVEMENT" onSelectPhase={vi.fn()} />,
    );
    expect(count(container, "success")).toBe(3);
    rerender(
      <TurnNavigator turns={TURNS} selectedPhase="1902-SPRING-MOVEMENT" onSelectPhase={vi.fn()} loading />,
    );
    expect(count(container, "success")).toBe(2);
    expect(count(container, "link")).toBe(1);
  });
});
