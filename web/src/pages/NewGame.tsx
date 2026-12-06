import { useEffect, useMemo, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import Container from "@cloudscape-design/components/container";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Form from "@cloudscape-design/components/form";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Spinner from "@cloudscape-design/components/spinner";
import Table from "@cloudscape-design/components/table";
import Textarea from "@cloudscape-design/components/textarea";
import { useNavigate } from "react-router-dom";

import type { GameConfig, ModelCatalogEntry, ProviderStatus } from "../api";
import { createGame, findCatalogEntry, getConfig, modelKey, modelLabel } from "../api";
import {
  buildModelOptions,
  buildPowerOverrides,
  deprecatedModelError,
  disabledProviderError,
  externalProviderNotices,
  selectionLabel,
  type ModelPair,
} from "../newGameModels";

const POWERS = ["AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"] as const;

export default function NewGame() {
  const navigate = useNavigate();
  const [defaultConfig, setDefaultConfig] = useState<GameConfig | null>(null);
  const [modelCatalog, setModelCatalog] = useState<ModelCatalogEntry[]>([]);
  const [providers, setProviders] = useState<ProviderStatus[] | undefined>(undefined);
  const [timing, setTiming] = useState<GameConfig["timing"] | null>(null);
  const [maxSpendUsd, setMaxSpendUsd] = useState("5");
  const [additionalInstructions, setAdditionalInstructions] = useState<Record<string, string>>({});
  const [memoryWindows, setMemoryWindows] = useState<Record<string, string>>({});
  const [modelSelections, setModelSelections] = useState<Record<string, ModelPair>>({});
  const [reasoningLevels, setReasoningLevels] = useState<Record<string, string>>({});
  const [debugTrace, setDebugTrace] = useState(false);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<{
    gameId: string;
    costEstimateUsd: { minimum: number; maximum: number };
    warning?: string;
  } | null>(null);

  useEffect(() => {
    getConfig()
      .then(({ defaultConfig, modelCatalog, providers }) => {
        setDefaultConfig(defaultConfig);
        setModelCatalog(modelCatalog);
        setProviders(providers);
        setTiming(defaultConfig.timing);
        setMaxSpendUsd(String(defaultConfig.budget.maxSpendUsd));
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, []);

  const entryLabel = useMemo(
    () => (entry: ModelCatalogEntry) => modelLabel(entry, providers),
    [providers],
  );
  const modelOptions = useMemo(
    () => buildModelOptions(modelCatalog, providers, entryLabel),
    [modelCatalog, providers, entryLabel],
  );

  if (loading) return <Spinner />;
  if (!defaultConfig || !timing) {
    return <Alert type="error">{error ?? "Unable to load game configuration."}</Alert>;
  }

  const selectedModel = (power: string): ModelPair =>
    modelSelections[power] ?? {
      provider: defaultConfig.powers[power].provider,
      modelId: defaultConfig.powers[power].modelId,
    };
  const effectiveModels = Object.fromEntries(
    POWERS.map((power) => [power, selectedModel(power)]),
  );
  const providerError = disabledProviderError(POWERS, effectiveModels, providers);
  const deprecatedError = deprecatedModelError(POWERS, effectiveModels, modelCatalog);
  const externalNotices = externalProviderNotices(POWERS, effectiveModels, providers);

  async function handleSubmit() {
    setError(null);
    if (providerError || deprecatedError) {
      setError(providerError || deprecatedError);
      return;
    }
    setSubmitting(true);
    try {
      const powers = buildPowerOverrides(
        POWERS,
        defaultConfig!.powers,
        modelSelections,
        additionalInstructions,
        memoryWindows,
        reasoningLevels,
        modelCatalog,
      );
      const response = await createGame({
        timing: timing!,
        budget: { maxSpendUsd: Number(maxSpendUsd) },
        ...(Object.keys(powers).length > 0 ? { powers } : {}),
      }, { debugTrace });
      setResult(response);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Form
      header={<Header variant="h1">New game</Header>}
      actions={
        <SpaceBetween direction="horizontal" size="xs">
          <Button variant="primary" loading={submitting} onClick={handleSubmit}>
            Start game
          </Button>
        </SpaceBetween>
      }
    >
      <SpaceBetween size="l">
        {error && <Alert type="error">{error}</Alert>}
        {result && (
          <Alert
            type={result.warning ? "warning" : "success"}
            header={`Game ${result.gameId} started`}
            action={<Button onClick={() => navigate(`/games/${result.gameId}`)}>Open replay</Button>}
          >
            Estimated cost: ${result.costEstimateUsd.minimum.toFixed(2)}–$
            {result.costEstimateUsd.maximum.toFixed(2)}
            {result.warning && <Box>{result.warning}</Box>}
            <Box>Thinking level changes are not reflected in this estimate.</Box>
          </Alert>
        )}

        <Container header={<Header variant="h2">Powers</Header>}>
          <SpaceBetween size="s">
            {modelCatalog.some((entry) => entry.reasoning && !entry.deprecated) && (
              <Alert type="warning">
                New thinking presets have not yet been live-validated and may fail or exceed the model call timeout.
              </Alert>
            )}
            {externalNotices.map((notice) => (
              <Alert key={notice} type="info">
                {notice}
              </Alert>
            ))}
            {deprecatedError && <Alert type="warning">{deprecatedError}</Alert>}
          <Table
            columnDefinitions={[
              { id: "power", header: "Power", cell: (item) => item.power },
              {
                id: "model",
                header: "Model",
                cell: (item) => {
                  const model = selectedModel(item.power);
                  return (
                    <Select
                      selectedOption={{
                        value: modelKey(model.provider, model.modelId),
                        label: selectionLabel(modelCatalog, model, providers, entryLabel),
                      }}
                      options={modelOptions}
                      filteringType="auto"
                      filteringPlaceholder="Find a model"
                      filteringAriaLabel={`Filter models for ${item.power}`}
                      filteringClearAriaLabel="Clear model filter"
                      noMatch="No matching models"
                      selectedAriaLabel="Selected"
                      invalid={
                        disabledProviderError([item.power], effectiveModels, providers) !== null ||
                        deprecatedModelError([item.power], effectiveModels, modelCatalog) !== null
                      }
                      onChange={({ detail }) => {
                        const entry = modelCatalog.find(
                          (candidate) =>
                            modelKey(candidate.provider, candidate.modelId) ===
                            detail.selectedOption.value,
                        );
                        if (!entry) return;
                        setModelSelections((prev) => ({
                          ...prev,
                          [item.power]: { provider: entry.provider, modelId: entry.modelId },
                        }));
                        setReasoningLevels((prev) => {
                          const next = { ...prev };
                          if (entry.reasoning) next[item.power] = entry.reasoning.default;
                          else delete next[item.power];
                          return next;
                        });
                      }}
                      ariaLabel={`Model for ${item.power}`}
                      expandToViewport
                    />
                  );
                },
              },
              {
                id: "thinking",
                header: "Thinking",
                cell: (item) => {
                  const entry = findCatalogEntry(modelCatalog, selectedModel(item.power));
                  if (!entry?.reasoning) return null;
                  const levels = entry.reasoning.levels.map((level) => ({
                    value: level.id,
                    label: level.label,
                  }));
                  const selected = reasoningLevels[item.power] ??
                    (modelSelections[item.power] ? undefined : defaultConfig.powers[item.power].reasoningLevel) ??
                    entry.reasoning.default;
                  return (
                    <Select
                      selectedOption={levels.find((level) => level.value === selected) ?? null}
                      options={levels}
                      onChange={({ detail }) => {
                        const value = detail.selectedOption.value;
                        if (value) {
                          setReasoningLevels((prev) => ({
                            ...prev,
                            [item.power]: value,
                          }));
                        }
                      }}
                      ariaLabel={`${entry.reasoning.label} for ${item.power}`}
                      expandToViewport
                    />
                  );
                },
              },
              {
                id: "memoryWindow",
                header: "Memory window (earlier game years)",
                cell: (item) => (
                  <Input
                    type="number"
                    inputMode="numeric"
                    ariaLabel={`Memory window in earlier game years for ${item.power}`}
                    placeholder={String(defaultConfig?.powers[item.power]?.memoryWindowYears ?? "")}
                    value={memoryWindows[item.power] ?? ""}
                    onChange={({ detail }) =>
                      setMemoryWindows((prev) => ({ ...prev, [item.power]: detail.value }))
                    }
                  />
                ),
              },
              {
                id: "override",
                header: "Additional instructions (optional)",
                cell: (item) => (
                  <Textarea
                    value={additionalInstructions[item.power] ?? ""}
                    onChange={({ detail }) =>
                      setAdditionalInstructions((prev) => ({ ...prev, [item.power]: detail.value }))
                    }
                    rows={1}
                  />
                ),
              },
            ]}
            items={POWERS.map((power) => ({ power }))}
            variant="embedded"
          />
          </SpaceBetween>
        </Container>

        <Container header={<Header variant="h2">Settings</Header>}>
          <ColumnLayout columns={2}>
            <FormField label="Max negotiation rounds per turn">
              <Input
                type="number"
                value={String(timing.maxNegotiationRounds)}
                onChange={({ detail }) =>
                  setTiming({ ...timing, maxNegotiationRounds: Number(detail.value) })
                }
              />
            </FormField>
            <FormField label="Max messages per agent per round">
              <Input
                type="number"
                value={String(timing.maxMessagesPerAgentPerRound)}
                onChange={({ detail }) =>
                  setTiming({ ...timing, maxMessagesPerAgentPerRound: Number(detail.value) })
                }
              />
            </FormField>
            <FormField label="Order retry limit">
              <Input
                type="number"
                value={String(timing.orderRetryLimit)}
                onChange={({ detail }) => setTiming({ ...timing, orderRetryLimit: Number(detail.value) })}
              />
            </FormField>
            <FormField label="Model call timeout (seconds)">
              <Input
                type="number"
                value={String(timing.modelCallTimeoutSeconds)}
                onChange={({ detail }) =>
                  setTiming({ ...timing, modelCallTimeoutSeconds: Number(detail.value) })
                }
              />
            </FormField>
            <FormField label="Max game turns">
              <Input
                type="number"
                value={String(timing.maxGameTurns)}
                onChange={({ detail }) => setTiming({ ...timing, maxGameTurns: Number(detail.value) })}
              />
            </FormField>
            <FormField
              label="Max immobilized seasons"
              description="Abort the game after a power produces nothing valid for this many consecutive seasons (0 disables)."
            >
              <Input
                type="number"
                value={String(timing.maxImmobilizedSeasons ?? 1)}
                onChange={({ detail }) =>
                  setTiming({ ...timing, maxImmobilizedSeasons: Number(detail.value) })
                }
              />
            </FormField>
            <FormField label="Budget (USD)">
              <Input type="number" value={maxSpendUsd} onChange={({ detail }) => setMaxSpendUsd(detail.value)} />
            </FormField>
          </ColumnLayout>
          <Checkbox checked={debugTrace} onChange={({ detail }) => setDebugTrace(detail.checked)}>
            Debug trace this game
          </Checkbox>
        </Container>
      </SpaceBetween>
    </Form>
  );
}
