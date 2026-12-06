import { describe, expect, it } from "vitest";

import type { ModelCatalogEntry, PowerSelection, ProviderStatus } from "./api";
import {
  buildModelOptions,
  buildPowerOverrides,
  deprecatedModelError,
  disabledProviderError,
  externalProviderNotices,
} from "./newGameModels";

const CATALOG: ModelCatalogEntry[] = [
  {
    provider: "bedrock-mantle",
    modelId: "openai.gpt-oss-120b",
    displayName: "GPT OSS 120B",
    inputPricePer1k: 0.1,
    outputPricePer1k: 0.2,
  },
  { provider: "ollama-cloud", modelId: "gpt-oss:120b", displayName: "GPT OSS 120B", billing: "subscription" },
  {
    provider: "huggingface",
    modelId: "gpt-oss:120b",
    displayName: "GPT OSS 120B",
    inputPricePer1k: 0.5,
    outputPricePer1k: 1,
  },
];

const PROVIDERS: ProviderStatus[] = [
  { provider: "bedrock-mantle", label: "Bedrock Mantle", external: false, enabled: true },
  { provider: "ollama-cloud", label: "Ollama Cloud", external: true, enabled: true },
  { provider: "huggingface", label: "Hugging Face", external: true, enabled: false },
];

const POWERS = ["FRANCE", "ITALY"] as const;
const DEFAULTS: Record<string, PowerSelection> = {
  FRANCE: { provider: "ollama-cloud", modelId: "gpt-oss:120b", additionalInstructions: null },
  ITALY: { provider: "bedrock-mantle", modelId: "openai.gpt-oss-120b", additionalInstructions: null },
};
const label = (entry: ModelCatalogEntry) => `${entry.displayName} - ${entry.provider}`;

describe("buildPowerOverrides", () => {
  it("sends a reasoning level only when it differs from the effective default", () => {
    const catalog: ModelCatalogEntry[] = [{
      ...CATALOG[0],
      reasoning: {
        label: "Thinking", default: "medium",
        levels: [
          { id: "medium", label: "Medium", additionalParams: {} },
          { id: "high", label: "High", additionalParams: {} },
        ],
      },
    }];
    expect(buildPowerOverrides(POWERS, DEFAULTS, {}, {}, {}, { ITALY: "medium" }, catalog)).toEqual({});
    expect(buildPowerOverrides(POWERS, DEFAULTS, {}, {}, {}, { ITALY: "high" }, catalog))
      .toEqual({ ITALY: { reasoningLevel: "high" } });
  });

  it("sends nothing when selections equal the defaults", () => {
    expect(
      buildPowerOverrides(POWERS, DEFAULTS, { FRANCE: { ...DEFAULTS.FRANCE } }, {}),
    ).toEqual({});
  });

  it("sends provider and modelId when only the provider differs for the same modelId", () => {
    expect(
      buildPowerOverrides(
        POWERS,
        DEFAULTS,
        { FRANCE: { provider: "huggingface", modelId: "gpt-oss:120b" } },
        {},
      ),
    ).toEqual({ FRANCE: { provider: "huggingface", modelId: "gpt-oss:120b" } });
  });

  it("sends the pair when only the modelId differs", () => {
    expect(
      buildPowerOverrides(
        POWERS,
        DEFAULTS,
        { ITALY: { provider: "bedrock-mantle", modelId: "other" } },
        {},
      ),
    ).toEqual({ ITALY: { provider: "bedrock-mantle", modelId: "other" } });
  });

  it("combines model and trimmed prompt overrides and ignores blank prompts", () => {
    expect(
      buildPowerOverrides(
        POWERS,
        DEFAULTS,
        { FRANCE: { provider: "huggingface", modelId: "gpt-oss:120b" } },
        { FRANCE: "  Be bold.  ", ITALY: "   " },
      ),
    ).toEqual({
      FRANCE: { provider: "huggingface", modelId: "gpt-oss:120b", additionalInstructions: "Be bold." },
    });
  });
});

describe("buildPowerOverrides memory window", () => {
  const defaults: Record<string, PowerSelection> = {
    FRANCE: { ...DEFAULTS.FRANCE, memoryWindowYears: 5 },
    ITALY: { ...DEFAULTS.ITALY, memoryWindowYears: 5 },
  };

  it("sends only memory windows that differ from the default", () => {
    expect(
      buildPowerOverrides(POWERS, defaults, {}, {}, { FRANCE: "3", ITALY: "5" }),
    ).toEqual({ FRANCE: { memoryWindowYears: 3 } });
  });

  it("ignores blank values", () => {
    expect(buildPowerOverrides(POWERS, defaults, {}, {}, { FRANCE: " " })).toEqual({});
  });
});

describe("buildModelOptions", () => {
  it("groups and sorts models by provider even when catalog entries are interleaved", () => {
    const catalog = [
      CATALOG[0],
      CATALOG[1],
      { ...CATALOG[0], modelId: "a-model", displayName: "A model" },
      CATALOG[2],
    ];
    const groups = buildModelOptions(catalog, PROVIDERS, label);
    expect(groups.map((group) => group.label)).toEqual(["Bedrock Mantle", "Hugging Face", "Ollama Cloud"]);
    expect(groups[0].options.map((option) => option.value)).toEqual([
      "bedrock-mantle::a-model",
      "bedrock-mantle::openai.gpt-oss-120b",
    ]);
  });

  it("omits deprecated entries without removing them from the catalog", () => {
    const catalog = [{ ...CATALOG[0], deprecated: true }, ...CATALOG.slice(1)];
    expect(buildModelOptions(catalog, PROVIDERS, label).flatMap((group) => group.options).map((option) => option.value))
      .not.toContain("bedrock-mantle::openai.gpt-oss-120b");
    expect(deprecatedModelError(POWERS, { FRANCE: DEFAULTS.FRANCE, ITALY: DEFAULTS.ITALY }, catalog))
      .toContain("ITALY");
    expect(catalog[0].displayName).toBe("GPT OSS 120B");
  });

  it("gives colliding modelIds distinct values and labels", () => {
    const options = buildModelOptions(CATALOG, PROVIDERS, label).flatMap((group) => group.options);

    const collided = options.filter((option) => option.description.startsWith("gpt-oss:120b"));
    expect(new Set(collided.map((option) => option.value)).size).toBe(2);
    expect(options.map((option) => option.value)).toHaveLength(new Set(options.map((o) => o.value)).size);
  });

  it("disables options of providers that are not enabled and notes subscription billing", () => {
    const options = buildModelOptions(CATALOG, PROVIDERS, label).flatMap((group) => group.options);
    const hf = options.find((option) => option.label.endsWith("huggingface"))!;
    const ollama = options.find((option) => option.label.endsWith("ollama-cloud"))!;

    expect(hf.disabled).toBe(true);
    expect(hf.description).toContain("Provider not enabled");
    expect(ollama.disabled).toBeUndefined();
    expect(ollama.description).toContain("Subscription billing");
  });

  it("treats every provider as enabled when the API sent no provider list", () => {
    expect(buildModelOptions(CATALOG, undefined, label).flatMap((group) => group.options).some((option) => option.disabled)).toBe(false);
  });
});

describe("disabledProviderError", () => {
  it("blocks a selection (including a default) on a disabled provider", () => {
    const message = disabledProviderError(
      POWERS,
      { FRANCE: { provider: "huggingface", modelId: "gpt-oss:120b" }, ITALY: DEFAULTS.ITALY },
      PROVIDERS,
    );

    expect(message).toContain("FRANCE");
    expect(message).toContain("Hugging Face");
    expect(message).not.toContain("ITALY");
  });

  it("returns null when every provider is enabled", () => {
    expect(
      disabledProviderError(POWERS, { FRANCE: DEFAULTS.FRANCE, ITALY: DEFAULTS.ITALY }, PROVIDERS),
    ).toBeNull();
  });
});

describe("externalProviderNotices", () => {
  it("names the external provider and affected powers only", () => {
    expect(
      externalProviderNotices(POWERS, { FRANCE: DEFAULTS.FRANCE, ITALY: DEFAULTS.ITALY }, PROVIDERS),
    ).toEqual(["Prompts and private press for FRANCE are sent to Ollama Cloud, outside AWS."]);
  });

  it("shows no notice when provider status is unavailable", () => {
    expect(
      externalProviderNotices(POWERS, { FRANCE: DEFAULTS.FRANCE, ITALY: DEFAULTS.ITALY }, undefined),
    ).toEqual([]);
  });
});
