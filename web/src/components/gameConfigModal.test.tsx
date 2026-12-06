import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { GameConfig, ModelCatalogEntry } from "../api";
import GameConfigModal from "./gameConfigModal";

const CATALOG: ModelCatalogEntry[] = [
  {
    provider: "bedrock-runtime",
    modelId: "global.anthropic.claude-sonnet-5",
    displayName: "Claude Sonnet 5",
    inputPricePer1k: 3,
    outputPricePer1k: 15,
  },
  {
    provider: "bedrock-mantle",
    modelId: "qwen.qwen3-32b",
    displayName: "Qwen 3 32B",
    inputPricePer1k: 0.5,
    outputPricePer1k: 2,
  },
];

const CONFIG: GameConfig = {
  map: "standard",
  powers: {
    AUSTRIA: { provider: "bedrock-runtime", modelId: "global.anthropic.claude-sonnet-5", additionalInstructions: null },
    RUSSIA: { provider: "bedrock-mantle", modelId: "qwen.qwen3-32b", additionalInstructions: "Play more aggressively." },
    // A power with a model id that's NOT in the catalog — the saved id is
    // the authoritative fallback (issue #119 acceptance criteria).
    ITALY: { provider: "bedrock-runtime", modelId: "global.unknown.model-x", additionalInstructions: null },
    TURKEY: { provider: "bedrock-runtime", modelId: "global.unknown.model-y", additionalInstructions: null, memoryWindowYears: 3 },
  },
  timing: {
    maxNegotiationRounds: 5,
    maxMessagesPerAgentPerRound: 9,
    orderRetryLimit: 3,
    modelCallTimeoutSeconds: 120,
    maxGameTurns: 8,
    maxImmobilizedSeasons: 2,
  },
  budget: { maxSpendUsd: 7.5 },
  promptVersion: "v2",
};

describe("GameConfigModal (issue #119)", () => {
  // Explicit cleanup — RTL auto-cleanup only registers when vitest `globals`
  // are enabled, which they are not in this repo (see LiveView.test.tsx).
  afterEach(() => {
    cleanup();
  });

  it("renders nothing when hidden", () => {
    render(<GameConfigModal visible={false} onClose={() => {}} config={CONFIG} modelCatalog={CATALOG} />);
    // Cloudscape renders the Modal through a portal on `document.body` and
    // keeps the `role=dialog` node mounted but hidden with an `awsui_hidden_*`
    // CSS class (display:none). In a real browser the whole subtree is
    // invisible; in jsdom the node is present in the DOM, so assert on the
    // class Cloudscape sets rather than on the node being absent.
    const dialog = document.querySelector("[role=dialog]");
    expect(dialog).not.toBeNull();
    expect([...(dialog as Element).classList.values()].some((c) => c.startsWith("awsui_hidden"))).toBe(
      true,
    );
  });

  it("renders the saved resolved configuration, not the current defaults", () => {
    render(<GameConfigModal visible onClose={() => {}} config={CONFIG} modelCatalog={CATALOG} />);
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Game configuration");
    // Powers + resolved model labels (catalog metadata available)
    expect(dialog).toHaveTextContent("AUSTRIA");
    expect(dialog).toHaveTextContent("Claude Sonnet 5");
    expect(dialog).toHaveTextContent("Qwen 3 32B");
    // Catalog-missing model id falls back to the saved identifier
    expect(dialog).toHaveTextContent("global.unknown.model-x");
    // Additional instructions surface per power
    expect(dialog).toHaveTextContent("Additional instructions: Play more aggressively.");
    expect(dialog).toHaveTextContent("Memory window: 3 earlier game years");
    // Timing
    expect(dialog).toHaveTextContent("Max negotiation rounds: 5");
    expect(dialog).toHaveTextContent("Max messages per agent per round: 9");
    expect(dialog).toHaveTextContent("Order retry limit: 3");
    expect(dialog).toHaveTextContent("Model call timeout (s): 120");
    expect(dialog).toHaveTextContent("Max game turns: 8");
    expect(dialog).toHaveTextContent("Max immobilized seasons: 2");
    // Budget + prompt version
    expect(dialog).toHaveTextContent("$7.5");
    expect(dialog).toHaveTextContent("v2");
  });

  it("falls back to the saved model identifier when catalog metadata is missing", () => {
    render(
      <GameConfigModal visible onClose={() => {}} config={CONFIG} modelCatalog={[]} />,
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("global.anthropic.claude-sonnet-5");
    expect(dialog).toHaveTextContent("qwen.qwen3-32b");
    expect(dialog).toHaveTextContent("global.unknown.model-x");
  });

  it("shows saved thinking levels and falls back to the id when metadata is missing", () => {
    const config = {
      ...CONFIG,
      powers: {
        ...CONFIG.powers,
        AUSTRIA: {
          ...CONFIG.powers.AUSTRIA,
          reasoningLevel: "high",
          memoryWindowYears: 0,
          additionalInstructions: "Be careful.",
        },
        ITALY: { ...CONFIG.powers.AUSTRIA, reasoningLevel: "always-4k" },
      },
    };
    const catalog = [{
      ...CATALOG[0],
      reasoning: {
        label: "Thinking", default: "high",
        levels: [{ id: "high", label: "High effort", additionalParams: {} }],
      },
    }];
    render(<GameConfigModal visible onClose={() => {}} config={config} modelCatalog={catalog} />);
    expect(screen.getByText(
      "Thinking: High effort · Memory window: 0 earlier game years · Additional instructions: Be careful.",
    )).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toHaveTextContent("Thinking: always-4k");
  });

  it("shows an explicit unavailable state when the saved config is missing", () => {
    render(<GameConfigModal visible onClose={() => {}} config={null} modelCatalog={CATALOG} />);
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("could not be loaded");
    // The UI never substitutes current defaults.
    expect(dialog).not.toHaveTextContent("Claude Sonnet 5");
  });

  it("closes via the footer Close button without side effects", async () => {
    const onClose = vi.fn();
    render(<GameConfigModal visible onClose={onClose} config={CONFIG} modelCatalog={CATALOG} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes via the X button (closeAriaLabel)", async () => {
    const onClose = vi.fn();
    render(<GameConfigModal visible onClose={onClose} config={CONFIG} modelCatalog={CATALOG} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Close game configuration" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes when Enter is pressed on the focused X button", async () => {
    const onClose = vi.fn();
    render(<GameConfigModal visible onClose={onClose} config={CONFIG} modelCatalog={CATALOG} />);
    const user = userEvent.setup();
    screen.getByRole("button", { name: "Close game configuration" }).focus();
    await user.keyboard("{Enter}");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes when Escape is pressed", async () => {
    const onClose = vi.fn();
    render(<GameConfigModal visible onClose={onClose} config={CONFIG} modelCatalog={CATALOG} />);
    // Cloudscape matches Escape on the legacy keyCode, which user-event does not populate.
    fireEvent.keyDown(screen.getByRole("button", { name: "Close game configuration" }), {
      key: "Escape",
      code: "Escape",
      keyCode: 27,
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("labels powers sharing a modelId with their own provider", () => {
    const catalog: ModelCatalogEntry[] = [
      { provider: "ollama-cloud", modelId: "gpt-oss:120b", displayName: "GPT OSS", billing: "subscription" },
      { provider: "huggingface", modelId: "gpt-oss:120b", displayName: "GPT OSS", inputPricePer1k: 1, outputPricePer1k: 2 },
    ];
    const config: GameConfig = {
      ...CONFIG,
      powers: {
        FRANCE: { provider: "ollama-cloud", modelId: "gpt-oss:120b", additionalInstructions: null },
        ITALY: { provider: "huggingface", modelId: "gpt-oss:120b", additionalInstructions: null },
      },
    };
    render(<GameConfigModal visible onClose={() => {}} config={config} modelCatalog={catalog} />);
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("FRANCE: GPT OSS - Ollama Cloud");
    expect(dialog).toHaveTextContent("ITALY: GPT OSS - Hugging Face");
  });

  it("shows the text of games saved with the legacy promptOverride field", () => {
    const config: GameConfig = {
      ...CONFIG,
      powers: {
        FRANCE: { provider: "bedrock-runtime", modelId: "global.anthropic.claude-sonnet-5", promptOverride: "Old text." },
      },
    };
    render(<GameConfigModal visible onClose={() => {}} config={config} modelCatalog={CATALOG} />);

    expect(screen.getByRole("dialog")).toHaveTextContent("Additional instructions: Old text.");
  });
});
