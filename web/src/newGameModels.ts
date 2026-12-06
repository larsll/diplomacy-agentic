// Pure model-selection logic for the New Game page. A model is identified by the
// (provider, modelId) pair: option values, selection state and override comparison all use both.

import type {
  ModelCatalogEntry,
  PowerSelection,
  ProviderStatus,
} from "./api";
import { findCatalogEntry, modelKey, providerLabel } from "./api";

export interface ModelPair {
  provider: string;
  modelId: string;
}

export const samePair = (a: ModelPair, b: ModelPair) =>
  a.provider === b.provider && a.modelId === b.modelId;

export function isProviderEnabled(provider: string, providers?: ProviderStatus[]): boolean {
  // An older API sends no provider list; a provider missing from the list is left to the backend.
  return providers?.find((candidate) => candidate.provider === provider)?.enabled ?? true;
}

export interface ModelOption {
  value: string;
  label: string;
  description: string;
  disabled?: boolean;
}

export interface ModelOptionGroup {
  label: string;
  options: ModelOption[];
}

export function buildModelOptions(
  catalog: ModelCatalogEntry[],
  providers: ProviderStatus[] | undefined,
  labelFor: (entry: ModelCatalogEntry) => string,
): ModelOptionGroup[] {
  const groups = new Map<string, ModelOptionGroup>();
  for (const entry of catalog) {
    if (entry.deprecated) continue;
    let group = groups.get(entry.provider);
    if (!group) {
      group = { label: providerLabel(entry.provider, providers), options: [] };
      groups.set(entry.provider, group);
    }
    const enabled = isProviderEnabled(entry.provider, providers);
    const notes = [entry.modelId];
    if (entry.billing === "subscription") {
      notes.push("Subscription billing: no USD cost, not covered by the USD budget");
    }
    if (!enabled) notes.push("Provider not enabled");
    group.options.push({
      value: modelKey(entry.provider, entry.modelId),
      label: labelFor(entry),
      description: notes.join(" · "),
      ...(!enabled && { disabled: true }),
    });
  }
  return [...groups.values()]
    .map((group) => ({
      ...group,
      options: group.options.sort((a, b) => a.label.localeCompare(b.label)),
    }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

export function deprecatedModelError(
  powers: readonly string[],
  effective: Record<string, ModelPair>,
  catalog: ModelCatalogEntry[],
): string | null {
  const blocked = powers.filter((power) => findCatalogEntry(catalog, effective[power])?.deprecated);
  return blocked.length
    ? `Deprecated model selected for: ${blocked.join(", ")}. Choose an available model.`
    : null;
}

/**
 * Per-power overrides to send to `POST /games`. A model override carries both `provider` and
 * `modelId` and is included only when the selected pair differs from the default pair.
 */
export function buildPowerOverrides(
  powers: readonly string[],
  defaults: Record<string, PowerSelection>,
  selections: Record<string, ModelPair | undefined>,
  additionalInstructions: Record<string, string>,
  memoryWindows: Record<string, string> = {},
  reasoningLevels: Record<string, string> = {},
  catalog: ModelCatalogEntry[] = [],
): Record<string, Partial<PowerSelection>> {
  const overrides: Record<string, Partial<PowerSelection>> = {};
  for (const power of powers) {
    const override: Partial<PowerSelection> = {};
    const selected = selections[power];
    if (selected && !samePair(selected, defaults[power])) {
      override.provider = selected.provider;
      override.modelId = selected.modelId;
    }
    const prompt = additionalInstructions[power]?.trim();
    if (prompt) override.additionalInstructions = prompt;
    const window = memoryWindows[power]?.trim();
    // Sent as typed (even if invalid) so the API layer is the sole validator.
    if (window && Number(window) !== defaults[power]?.memoryWindowYears) {
      override.memoryWindowYears = Number(window);
    }
    const level = reasoningLevels[power];
    const entry = findCatalogEntry(catalog, selected ?? defaults[power]);
    const baseline = samePair(selected ?? defaults[power], defaults[power])
      ? defaults[power].reasoningLevel ?? entry?.reasoning?.default
      : entry?.reasoning?.default;
    if (level && level !== baseline) override.reasoningLevel = level;
    if (Object.keys(override).length > 0) overrides[power] = override;
  }
  return overrides;
}

/** Error message for powers whose effective model belongs to a provider that is not enabled. */
export function disabledProviderError(
  powers: readonly string[],
  effective: Record<string, ModelPair>,
  providers: ProviderStatus[] | undefined,
): string | null {
  const blocked = powers.filter(
    (power) => !isProviderEnabled(effective[power].provider, providers),
  );
  if (blocked.length === 0) return null;
  const details = blocked.map(
    (power) =>
      `${power} (${effective[power].modelId} - ${providerLabel(effective[power].provider, providers)})`,
  );
  return `Provider not enabled for: ${details.join(", ")}. Choose a model from an enabled provider.`;
}

/** Notice for powers whose model runs on an external (non-AWS) provider, grouped by provider. */
export function externalProviderNotices(
  powers: readonly string[],
  effective: Record<string, ModelPair>,
  providers: ProviderStatus[] | undefined,
): string[] {
  const byProvider = new Map<string, string[]>();
  for (const power of powers) {
    const { provider } = effective[power];
    if (!providers?.find((candidate) => candidate.provider === provider)?.external) continue;
    byProvider.set(provider, [...(byProvider.get(provider) ?? []), power]);
  }
  return [...byProvider].map(
    ([provider, names]) =>
      `Prompts and private press for ${names.join(", ")} are sent to ${providerLabel(provider, providers)}, outside AWS.`,
  );
}

export function selectionLabel(
  catalog: ModelCatalogEntry[],
  selection: ModelPair,
  providers: ProviderStatus[] | undefined,
  labelFor: (entry: ModelCatalogEntry) => string,
): string {
  const entry = findCatalogEntry(catalog, selection);
  return entry
    ? labelFor(entry)
    : `${selection.modelId} - ${providerLabel(selection.provider, providers)}`;
}
