import createWrapper from "@cloudscape-design/components/test-utils/dom";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createGame, getConfig, type ConfigResponse, type GameConfig } from "../api";
import NewGame from "./NewGame";

const navigate = vi.fn();

vi.mock("react-router-dom", async (importOriginal) => ({
  ...await importOriginal<typeof import("react-router-dom")>(),
  useNavigate: () => navigate,
}));

vi.mock("../api", async (importOriginal) => ({
  ...await importOriginal<typeof import("../api")>(),
  createGame: vi.fn(),
  getConfig: vi.fn(),
}));

const POWER_NAMES = ["AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"];

const DEFAULT_CONFIG: GameConfig = {
  map: "standard",
  powers: Object.fromEntries(
    POWER_NAMES.map((power) => [
      power,
      { provider: "bedrock-runtime", modelId: "model-a", additionalInstructions: null, memoryWindowYears: 2 },
    ]),
  ),
  timing: {
    maxNegotiationRounds: 3,
    maxMessagesPerAgentPerRound: 4,
    orderRetryLimit: 2,
    modelCallTimeoutSeconds: 90,
    maxGameTurns: 10,
  },
  budget: { maxSpendUsd: 5 },
  promptVersion: "v1",
};

const CONFIG: ConfigResponse = {
  defaultConfig: DEFAULT_CONFIG,
  modelCatalog: [
    { provider: "bedrock-runtime", modelId: "model-a", displayName: "Model A" },
    { provider: "bedrock-runtime", modelId: "model-b", displayName: "Model B" },
  ],
};

const CREATED = {
  gameId: "game-77",
  status: "RUNNING",
  costEstimateUsd: { minimum: 1.5, maximum: 3.25 },
};

describe("NewGame", () => {
  let user: ReturnType<typeof userEvent.setup>;
  let container: HTMLElement;

  beforeEach(() => {
    vi.mocked(getConfig).mockResolvedValue(CONFIG);
    user = userEvent.setup();
  });

  afterEach(() => {
    cleanup();
    vi.resetAllMocks();
    navigate.mockReset();
  });

  async function renderForm() {
    container = render(
      <MemoryRouter>
        <NewGame />
      </MemoryRouter>,
    ).container;
    await screen.findByText("Start game");
  }

  const startButton = () => screen.getByRole("button", { name: "Start game" });

  it("blocks deprecated default models and explains how to replace them", async () => {
    vi.mocked(getConfig).mockResolvedValue({
      ...CONFIG,
      modelCatalog: [{ ...CONFIG.modelCatalog[0], deprecated: true }, CONFIG.modelCatalog[1]],
    });
    await renderForm();
    expect(screen.getByText(/Deprecated model selected for:/)).toHaveTextContent("AUSTRIA");
    await user.click(startButton());
    expect(createGame).not.toHaveBeenCalled();
  });

  it("groups models by provider and filters them before selecting a model", async () => {
    vi.mocked(getConfig).mockResolvedValue({
      ...CONFIG,
      modelCatalog: [
        ...CONFIG.modelCatalog,
        { provider: "ollama-cloud", modelId: "model-b", displayName: "Model B" },
        { provider: "huggingface", modelId: "retired", displayName: "Retired", deprecated: true },
      ],
      providers: [
        { provider: "bedrock-runtime", label: "Bedrock Runtime", external: false, enabled: true },
        { provider: "ollama-cloud", label: "Ollama Cloud", external: true, enabled: true },
        { provider: "huggingface", label: "Hugging Face", external: true, enabled: true },
      ],
    });
    vi.mocked(createGame).mockResolvedValue(CREATED);
    await renderForm();
    await user.click(screen.getByLabelText("Model for AUSTRIA"));
    expect(screen.getByText("Bedrock Runtime")).toBeInTheDocument();
    expect(screen.getByText("Ollama Cloud")).toBeInTheDocument();
    expect(screen.queryByText("Hugging Face")).not.toBeInTheDocument();

    const filter = screen.getByLabelText("Filter models for AUSTRIA");
    await user.type(filter, "model-a");
    expect(screen.getAllByRole("option")).toHaveLength(1);
    expect(screen.queryByText("Ollama Cloud")).not.toBeInTheDocument();
    await user.clear(filter);
    await user.type(filter, "ollama");
    expect(screen.queryByText("Bedrock Runtime")).not.toBeInTheDocument();
    await user.click(screen.getByRole("option"));
    await user.click(startButton());
    expect(createGame).toHaveBeenLastCalledWith(
      expect.objectContaining({ powers: { AUSTRIA: { provider: "ollama-cloud", modelId: "model-b" } } }),
      { debugTrace: false },
    );

    await user.click(screen.getByLabelText("Model for AUSTRIA"));
    await user.type(screen.getByLabelText("Filter models for AUSTRIA"), "no-such-model");
    expect(screen.getByText("No matching models")).toBeInTheDocument();
  });

  it("offers per-power thinking and resets it when the model changes", async () => {
    vi.mocked(getConfig).mockResolvedValue({
      ...CONFIG,
      modelCatalog: [
        {
          ...CONFIG.modelCatalog[0],
          reasoning: {
            label: "Thinking", default: "medium",
            levels: [
              { id: "medium", label: "Medium", additionalParams: {} },
              { id: "high", label: "High", additionalParams: {} },
            ],
          },
        },
        CONFIG.modelCatalog[1],
      ],
    });
    vi.mocked(createGame).mockResolvedValue(CREATED);
    await renderForm();
    expect(screen.queryByText(/New thinking presets have not yet been live-validated/)).not.toBeInTheDocument();
    await user.click(screen.getByLabelText("Thinking for AUSTRIA"));
    await user.click(await screen.findByText("High"));
    await user.click(startButton());
    expect(createGame).toHaveBeenLastCalledWith(
      expect.objectContaining({ powers: { AUSTRIA: { reasoningLevel: "high" } } }),
      { debugTrace: false },
    );
    await user.click(screen.getByLabelText("Model for AUSTRIA"));
    await user.click(await screen.findByText("Model B - Bedrock Runtime"));
    expect(screen.queryByLabelText("Thinking for AUSTRIA")).not.toBeInTheDocument();
    await user.click(startButton());
    expect(createGame).toHaveBeenLastCalledWith(
      expect.objectContaining({ powers: { AUSTRIA: { provider: "bedrock-runtime", modelId: "model-b" } } }),
      { debugTrace: false },
    );
  });

  it("submits the loaded defaults without any per-power overrides", async () => {
    vi.mocked(createGame).mockResolvedValue(CREATED);
    await renderForm();

    await user.click(startButton());

    expect(createGame).toHaveBeenCalledWith(
      { timing: DEFAULT_CONFIG.timing, budget: { maxSpendUsd: 5 } },
      { debugTrace: false },
    );
    expect(await screen.findByText("Game game-77 started")).toBeInTheDocument();
    expect(container.textContent).toContain("Estimated cost: $1.50–$3.25");
  });

  it("sends edited settings, the budget, additional instructions and memory overrides, and the debug flag", async () => {
    vi.mocked(createGame).mockResolvedValue(CREATED);
    await renderForm();

    const budget = screen.getByLabelText("Budget (USD)");
    await user.clear(budget);
    await user.type(budget, "12");
    const rounds = screen.getByLabelText("Max negotiation rounds per turn");
    await user.clear(rounds);
    await user.type(rounds, "5");
    const memory = screen.getByLabelText("Memory window in earlier game years for FRANCE");
    await user.type(memory, "4");
    const persona = createWrapper(container).findAllTextareas()[2].findNativeTextarea().getElement();
    await user.type(persona, "  Be cautious  ");
    await user.click(screen.getByLabelText("Debug trace this game"));
    await user.click(startButton());

    expect(createGame).toHaveBeenCalledWith(
      {
        timing: { ...DEFAULT_CONFIG.timing, maxNegotiationRounds: 5 },
        budget: { maxSpendUsd: 12 },
        powers: { FRANCE: { memoryWindowYears: 4, additionalInstructions: "Be cautious" } },
      },
      { debugTrace: true },
    );
  });

  it("opens the replay for the created game and surfaces a server warning", async () => {
    vi.mocked(createGame).mockResolvedValue({ ...CREATED, warning: "Close to the budget" });
    await renderForm();

    await user.click(startButton());
    await screen.findByText("Game game-77 started");
    expect(container.textContent).toContain("Close to the budget");
    await user.click(screen.getByRole("button", { name: "Open replay" }));

    expect(navigate).toHaveBeenCalledWith("/games/game-77");
  });

  it("shows the API error, starts no game, and lets the user retry", async () => {
    vi.mocked(createGame)
      .mockRejectedValueOnce(new Error("Budget too low"))
      .mockResolvedValueOnce(CREATED);
    await renderForm();

    await user.click(startButton());

    expect(await screen.findByText("Budget too low")).toBeInTheDocument();
    expect(screen.queryByText(/started/)).not.toBeInTheDocument();
    expect(startButton()).toBeEnabled();

    await user.click(startButton());

    expect(await screen.findByText("Game game-77 started")).toBeInTheDocument();
    expect(screen.queryByText("Budget too low")).not.toBeInTheDocument();
  });

  it("refuses to start when a selected model's provider is not enabled", async () => {
    vi.mocked(getConfig).mockResolvedValue({
      ...CONFIG,
      providers: [{ provider: "bedrock-runtime", label: "Bedrock", external: false, enabled: false }],
    });
    await renderForm();

    await user.click(startButton());

    expect(await screen.findByText(/Provider not enabled for: AUSTRIA/)).toBeInTheDocument();
    expect(createGame).not.toHaveBeenCalled();
  });

  it("shows why the form is unavailable when the configuration cannot be loaded", async () => {
    vi.mocked(getConfig).mockRejectedValue(new Error("Config service down"));

    render(
      <MemoryRouter>
        <NewGame />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Config service down")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start game" })).not.toBeInTheDocument();
  });
});
