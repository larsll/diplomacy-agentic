import { describe, expect, it } from "vitest";

import {
  findCatalogEntry,
  hasMeteredPricing,
  modelKey,
  modelLabel,
  providerLabel,
  resolveModelLabel,
  type ModelCatalogEntry,
  type ProviderStatus,
} from "./api";

const CATALOG: ModelCatalogEntry[] = [
  {
    provider: "bedrock-mantle",
    modelId: "openai.gpt-oss-120b",
    displayName: "GPT OSS 120B",
    inputPricePer1k: 0.1,
    outputPricePer1k: 0.2,
  },
  {
    provider: "ollama-cloud",
    modelId: "gpt-oss:120b",
    displayName: "GPT OSS 120B",
    billing: "subscription",
  },
  {
    provider: "huggingface",
    modelId: "gpt-oss:120b",
    displayName: "GPT OSS 120B",
    inputPricePer1k: 0.5,
    outputPricePer1k: 1,
  },
  {
    provider: "bedrock-runtime",
    modelId: "global.only-one",
    displayName: "Only One",
    inputPricePer1k: 3,
    outputPricePer1k: 15,
  },
];

const PROVIDERS: ProviderStatus[] = [
  { provider: "ollama-cloud", label: "Ollama Cloud (ops)", external: true, enabled: true },
];

describe("model identity", () => {
  it("builds pair keys that differ across providers for the same modelId", () => {
    expect(modelKey("ollama-cloud", "gpt-oss:120b")).not.toBe(modelKey("huggingface", "gpt-oss:120b"));
  });

  it("resolves colliding modelIds by provider and modelId", () => {
    const ollama = findCatalogEntry(CATALOG, { provider: "ollama-cloud", modelId: "gpt-oss:120b" });
    const hf = findCatalogEntry(CATALOG, { provider: "huggingface", modelId: "gpt-oss:120b" });

    expect(ollama?.billing).toBe("subscription");
    expect(hf?.inputPricePer1k).toBe(0.5);
  });

  it("does not fall back to another provider when the pair is unknown", () => {
    expect(
      findCatalogEntry(CATALOG, { provider: "bedrock-runtime", modelId: "gpt-oss:120b" }),
    ).toBeUndefined();
  });

  it("resolves a legacy modelId-only record only when exactly one entry matches", () => {
    expect(findCatalogEntry(CATALOG, { modelId: "global.only-one" })?.provider).toBe("bedrock-runtime");
    expect(findCatalogEntry(CATALOG, { modelId: "gpt-oss:120b" })).toBeUndefined();
    expect(findCatalogEntry(CATALOG, { modelId: "missing" })).toBeUndefined();
  });

  it("shows the raw modelId for an ambiguous legacy record", () => {
    expect(resolveModelLabel(CATALOG, { modelId: "gpt-oss:120b" })).toBe("gpt-oss:120b");
    expect(resolveModelLabel(CATALOG, { modelId: "global.only-one" })).toBe("Only One - Bedrock Runtime");
  });

  it("labels colliding models with their own provider", () => {
    expect(resolveModelLabel(CATALOG, { provider: "huggingface", modelId: "gpt-oss:120b" })).toBe(
      "GPT OSS 120B - Hugging Face",
    );
    expect(resolveModelLabel(CATALOG, { provider: "ollama-cloud", modelId: "gpt-oss:120b" })).toBe(
      "GPT OSS 120B - Ollama Cloud",
    );
  });
});

describe("provider labels", () => {
  it("prefers labels from the config response and falls back to the built-in map", () => {
    expect(providerLabel("ollama-cloud", PROVIDERS)).toBe("Ollama Cloud (ops)");
    expect(providerLabel("huggingface", PROVIDERS)).toBe("Hugging Face");
    expect(providerLabel("bedrock-mantle")).toBe("Bedrock Mantle");
    expect(providerLabel("future-provider")).toBe("future-provider");
    expect(modelLabel(CATALOG[1], PROVIDERS)).toBe("GPT OSS 120B - Ollama Cloud (ops)");
  });
});

describe("hasMeteredPricing", () => {
  it("is false for subscription, unpriced and missing entries", () => {
    expect(hasMeteredPricing(CATALOG[0])).toBe(true);
    expect(hasMeteredPricing(CATALOG[1])).toBe(false);
    expect(
      hasMeteredPricing({ provider: "p", modelId: "m", displayName: "M", inputPricePer1k: 1 }),
    ).toBe(false);
    expect(hasMeteredPricing(undefined)).toBe(false);
  });
});
