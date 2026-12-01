import { cleanup, render } from "@testing-library/react";
import createWrapper from "@cloudscape-design/components/test-utils/dom";
import { afterEach, describe, expect, it } from "vitest";

import type { ShowcaseModelStats, ShowcaseStats } from "../api";
import ShowcaseResults from "./showcaseResults";

afterEach(() => cleanup());

const MODEL: ShowcaseModelStats = {
  provider: "bedrock-runtime",
  modelId: "m1",
  displayName: "Model One",
  scored: true,
  seats: 2,
  meanHts: 5.2857,
  minHts: -1.2,
  maxHts: 10,
  costUsd: 5.68,
  costPerSeatUsd: 2.84,
  eliminated: 0,
  degradedQuality: 1,
  orders: 100,
  simpleShare: 0.56,
  mediumShare: 0.25,
  highShare: 0.19,
  offensiveShare: 0.29,
  defensiveShare: 0.71,
  moves: { low: [105, 155], medium: [25, 31], high: [0, 0], all: [130, 186] },
  seatResults: [{ game: 1, power: "ENGLAND", finalSupplyCenters: 10, hts: 4, winner: true }],
};

const STATS: ShowcaseStats = {
  models: [MODEL, { ...MODEL, modelId: "m2", displayName: "Model Two", scored: false, meanHts: -2.5 }],
  powerBaselines: { ENGLAND: 6 },
  finalSupplyCenters: [
    { game: 1, powers: { ENGLAND: { finalSupplyCenters: 10, winner: true, model: "Model One" } } },
  ],
};

describe("ShowcaseResults", () => {
  it("formats scores, seats, move rates and the winner", () => {
    const { container } = render(<ShowcaseResults stats={STATS} gameCount={1} />);
    const tables = createWrapper(container).findAllTables();
    const text = tables.map((table) => table.getElement().textContent ?? "");

    expect(tables).toHaveLength(5);
    expect(text[0]).toContain("Model One");
    expect(text[0]).toContain("+5.29");
    expect(text[0]).toContain("Model Two (unscored)");
    expect(text[0]).toContain("-1.2 / +10.0");
    expect(text[1]).toContain("+4.0 (ENG)");
    expect(text[2]).toContain("44%");
    expect(text[3]).toContain("68% (105/155)");
    expect(text[4]).toContain("10 (winner)");
    expect(text[4]).toContain("6.00");

    // Move success table: columns are Model, Simple, Medium, High, All; the model has
    // no high-complexity moves, so that cell shows a dash instead of a rate.
    const cell = (column: number) => tables[3].findBodyCell(1, column)?.getElement().textContent;
    expect([1, 2, 3, 4, 5].map(cell)).toEqual([
      "Model One",
      "68% (105/155)",
      "81% (25/31)",
      "-",
      "70% (130/186)",
    ]);
  });
});
