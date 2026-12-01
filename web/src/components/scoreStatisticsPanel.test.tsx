import createWrapper from "@cloudscape-design/components/test-utils/dom";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import type { Frame, ModelCatalogEntry, ModelRef } from "../api";
import ScoreStatisticsPanel, { type NotableEvent } from "./scoreStatisticsPanel";
import type { BoardPayload } from "./replayMapSvg";

const METERED: ModelCatalogEntry = {
  provider: "bedrock-runtime",
  modelId: "metered-model",
  displayName: "Metered",
  inputPricePer1k: 1,
  outputPricePer1k: 2,
};
const SUBSCRIPTION: ModelCatalogEntry = {
  provider: "copilot",
  modelId: "sub-model",
  displayName: "Subscription",
  billing: "subscription",
};
const NARRATOR: ModelCatalogEntry = {
  provider: "bedrock-runtime",
  modelId: "global.anthropic.claude-haiku-5-5",
  displayName: "Narrator model",
  inputPricePer1k: 1,
  outputPricePer1k: 1,
};

const BOARD: BoardPayload = {
  phase: "1901-SPRING-MOVEMENT",
  units: [
    { power: "FRANCE", type: "ARMY", location: "PAR" },
    { power: "FRANCE", type: "ARMY", location: "MAR" },
    { power: "FRANCE", type: "FLEET", location: "BRE" },
    { power: "ENGLAND", type: "FLEET", location: "LON" },
  ],
  supplyCenters: {
    FRANCE: ["PAR", "MAR", "BRE"],
    ENGLAND: ["LON", "EDI"],
    // Eliminated powers stay listed with no centres.
    ITALY: [],
  },
};

function usageFrame(phase: string, actor: string, tokens: { input: number; output: number; calls?: number }, sequence = "1"): Frame {
  return {
    sequence,
    type: "ORDERS_ACCEPTED",
    phase,
    timestamp: "2026-09-01T00:00:00Z",
    payload: {
      power: actor,
      tokenUsage: {
        modelCallCount: tokens.calls ?? 1,
        inputTokens: tokens.input,
        outputTokens: tokens.output,
        cacheReadInputTokens: 0,
        cacheWriteInputTokens: 0,
      },
    },
  };
}

// RTL's auto-cleanup only registers when vitest `globals` is on, so unmount explicitly.
afterEach(cleanup);

function renderPanel(overrides: Partial<Parameters<typeof ScoreStatisticsPanel>[0]> = {}) {
  const props = {
    board: BOARD,
    selectedPhase: "S1901M",
    phaseFrames: [] as Frame[],
    cumulativeFrames: [] as Frame[],
    notableEvents: [] as NotableEvent[],
    powers: ["FRANCE", "ENGLAND"],
    powerModels: {} as Record<string, ModelRef>,
    modelCatalog: [METERED, SUBSCRIPTION, NARRATOR],
    ...overrides,
  };
  return render(<ScoreStatisticsPanel {...props} />);
}

function tableRows(container: HTMLElement, tableIndex = 0): string[][] {
  const table = createWrapper(container).findAllTables()[tableIndex];
  return table.findRows().map((row) => row.findAll("td").map((cell) => cell.getElement().textContent ?? ""));
}

function headers(container: HTMLElement): string[] {
  return createWrapper(container)
    .findAllTables()[0]
    .findColumnHeaders()
    .map((header) => header.getElement().textContent ?? "");
}

async function selectScope(container: HTMLElement, id: string) {
  await userEvent.click(createWrapper(container).findSegmentedControl()!.findSegmentById(id)!.getElement());
}

async function openTab(container: HTMLElement, id: string) {
  await userEvent.click(createWrapper(container).findTabs()!.findTabLinkById(id)!.getElement());
}

describe("ScoreStatisticsPanel score tab", () => {
  it("lists every power with centre, army and fleet counts, sorted by name", () => {
    const { container } = renderPanel();

    expect(tableRows(container)).toEqual([
      ["ENGLAND", "2", "0", "1"],
      ["FRANCE", "3", "2", "1"],
      ["ITALY", "0", "0", "0"],
    ]);
  });

  it("includes a power that only has units, with zero centres", () => {
    const { container } = renderPanel({
      board: { ...BOARD, units: [{ power: "RUSSIA", type: "ARMY", location: "MOS" }], supplyCenters: {} },
    });

    expect(tableRows(container)).toEqual([["RUSSIA", "0", "1", "0"]]);
  });
});

describe("ScoreStatisticsPanel notable events", () => {
  it("says so when nothing notable happened", async () => {
    const { container } = renderPanel();

    await openTab(container, "notable-events");

    expect(screen.getByText("No notable events yet.")).toBeInTheDocument();
  });

  it("shows a badge for each kind of event on its phase", async () => {
    const { container } = renderPanel({
      notableEvents: [
        { phase: "S1901M", degraded: 2, eliminated: false, gameEnd: false },
        { phase: "F1902M", degraded: 0, eliminated: true, gameEnd: true },
        { phase: "S1903M", degraded: 1, eliminated: false, gameEnd: false },
      ],
    });

    await openTab(container, "notable-events");

    expect(tableRows(container)).toEqual([
      ["S1901M", "2 degraded"],
      ["F1902M", "EliminationGame end"],
      ["S1903M", "1 degraded"],
    ]);
  });
});

describe("ScoreStatisticsPanel statistics tab", () => {
  const resolution = (phase: string, power: string, result: string): Frame => ({
    sequence: "1",
    type: "RESOLUTION",
    phase,
    timestamp: "",
    payload: [{ power, result, classification: "OFFENSIVE", complexity: "LOW" }] as unknown as Frame["payload"],
  });

  it("switches between this phase and everything up to it", async () => {
    const { container } = renderPanel({
      phaseFrames: [resolution("S1901M", "FRANCE", "succeeded")],
      cumulativeFrames: [resolution("S1901M", "FRANCE", "succeeded"), resolution("F1901M", "FRANCE", "bounced")],
    });
    await openTab(container, "statistics");

    const resolutionCell = (power: string) => tableRows(container).find((row) => row[0] === power)![3];
    expect(resolutionCell("FRANCE")).toBe("Moved 1");

    await selectScope(container, "cumulative");

    expect(resolutionCell("FRANCE")).toBe("Moved 1 · Bounced 1");
    expect(resolutionCell("ENGLAND")).toBe("-");
  });
});

describe("ScoreStatisticsPanel tokens tab", () => {
  it("says so when no usage was recorded", async () => {
    const { container } = renderPanel();

    await openTab(container, "tokens");

    expect(screen.getByText("No token usage recorded.")).toBeInTheDocument();
  });

  it("prices each power by its model and sums the total", async () => {
    const { container } = renderPanel({
      cumulativeFrames: [
        usageFrame("S1901M", "FRANCE", { input: 1000, output: 500 }, "1"),
        usageFrame("S1901M", "ENGLAND", { input: 2000, output: 1000, calls: 2 }, "2"),
      ],
      powerModels: {
        FRANCE: { provider: "bedrock-runtime", modelId: "metered-model" },
        ENGLAND: { provider: "bedrock-runtime", modelId: "metered-model" },
      },
    });

    await openTab(container, "tokens");

    const rows = Object.fromEntries(tableRows(container).map((row) => [row[0], row]));
    // calls, cost, input, avg input/call, output
    expect(rows["FRANCE"].slice(1, 6)).toEqual(["1", "$2.0000", "1,000", "1,000", "500"]);
    expect(rows["ENGLAND"].slice(1, 6)).toEqual(["2", "$4.0000", "2,000", "1,000", "1,000"]);
    expect(rows["Total"].slice(1, 6)).toEqual(["3", "$6.0000", "3,000", "1,000", "1,500"]);
    // The Narrator has no usage: no calls, so no average, and its zero usage costs $0.
    expect(rows["Narrator"].slice(1, 6)).toEqual(["0", "$0.0000", "0", "-", "0"]);
  });

  it("reports n/a for an unpriced power and for the total that includes it", async () => {
    const { container } = renderPanel({
      cumulativeFrames: [
        usageFrame("S1901M", "FRANCE", { input: 1000, output: 500 }, "1"),
        usageFrame("S1901M", "ENGLAND", { input: 1000, output: 500 }, "2"),
      ],
      // ENGLAND has no model, so its cost is unknown and the total cannot be a number.
      powerModels: { FRANCE: { provider: "bedrock-runtime", modelId: "metered-model" } },
    });

    await openTab(container, "tokens");

    const rows = Object.fromEntries(tableRows(container).map((row) => [row[0], row]));
    expect(rows["FRANCE"][2]).toBe("$2.0000");
    expect(rows["ENGLAND"][2]).toBe("n/a");
    expect(rows["Total"][2]).toBe("n/a");
    expect(screen.queryByText(/subscription-billed models have no per-token/)).not.toBeInTheDocument();
  });

  it("explains n/a for subscription-billed models and never shows $0 for them", async () => {
    const { container } = renderPanel({
      cumulativeFrames: [usageFrame("S1901M", "FRANCE", { input: 1000, output: 500 }, "1")],
      powerModels: { FRANCE: { provider: "copilot", modelId: "sub-model" } },
    });

    await openTab(container, "tokens");

    const rows = Object.fromEntries(tableRows(container).map((row) => [row[0], row]));
    expect(rows["FRANCE"][2]).toBe("n/a");
    expect(screen.getByText(/subscription-billed models have no per-token USD cost/)).toBeInTheDocument();
  });

  it("does not explain n/a when the subscription-billed power has not run", async () => {
    const { container } = renderPanel({
      cumulativeFrames: [usageFrame("S1901M", "FRANCE", { input: 1000, output: 500 }, "1")],
      powerModels: {
        FRANCE: { provider: "bedrock-runtime", modelId: "metered-model" },
        ENGLAND: { provider: "copilot", modelId: "sub-model" },
      },
    });

    await openTab(container, "tokens");

    expect(screen.queryByText(/subscription-billed models have no per-token/)).not.toBeInTheDocument();
  });

  it("prices the Narrator with its fixed model", async () => {
    const { container } = renderPanel({
      cumulativeFrames: [
        {
          sequence: "1",
          type: "NARRATION",
          phase: "S1901M",
          timestamp: "",
          payload: {
            tokenUsage: {
              modelCallCount: 1,
              inputTokens: 3000,
              outputTokens: 0,
              cacheReadInputTokens: 0,
              cacheWriteInputTokens: 0,
            },
          },
        },
      ],
    });

    await openTab(container, "tokens");

    const narrator = tableRows(container).find((row) => row[0] === "Narrator")!;
    expect(narrator[2]).toBe("$3.0000");
  });

  it("switches the columns between this phase and the running total", async () => {
    const { container } = renderPanel({
      selectedPhase: "F1901M",
      cumulativeFrames: [
        usageFrame("S1901M", "FRANCE", { input: 1000, output: 100 }, "1"),
        usageFrame("F1901M", "FRANCE", { input: 400, output: 40 }, "2"),
      ],
      powerModels: { FRANCE: { provider: "bedrock-runtime", modelId: "metered-model" } },
    });
    await openTab(container, "tokens");

    const france = () => tableRows(container).find((row) => row[0] === "FRANCE")!;
    expect(headers(container)[1]).toBe("Calls this phase");
    expect(france()[3]).toBe("400");

    await selectScope(container, "accumulated");

    expect(headers(container)[1]).toBe("Calls up to this phase");
    expect(france()[3]).toBe("1,400");
  });
});
