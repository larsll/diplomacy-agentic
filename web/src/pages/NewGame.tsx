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

import type { GameConfig, ModelCatalogEntry, PowerSelection } from "../api";
import { createGame, getConfig, modelLabel } from "../api";

const POWERS = ["AUSTRIA", "ENGLAND", "FRANCE", "GERMANY", "ITALY", "RUSSIA", "TURKEY"] as const;

export default function NewGame() {
  const navigate = useNavigate();
  const [defaultConfig, setDefaultConfig] = useState<GameConfig | null>(null);
  const [modelCatalog, setModelCatalog] = useState<ModelCatalogEntry[]>([]);
  const [timing, setTiming] = useState<GameConfig["timing"] | null>(null);
  const [maxSpendUsd, setMaxSpendUsd] = useState("5");
  const [promptOverrides, setPromptOverrides] = useState<Record<string, string>>({});
  const [modelSelections, setModelSelections] = useState<Record<string, string>>({});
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
      .then(({ defaultConfig, modelCatalog }) => {
        setDefaultConfig(defaultConfig);
        setModelCatalog(modelCatalog);
        setTiming(defaultConfig.timing);
        setMaxSpendUsd(String(defaultConfig.budget.maxSpendUsd));
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, []);

  const modelDisplayName = useMemo(() => {
    const catalog = new Map(modelCatalog.map((entry) => [entry.modelId, modelLabel(entry)]));
    return (modelId: string) => catalog.get(modelId) ?? modelId;
  }, [modelCatalog]);
  const modelOptions = useMemo(
    () =>
      modelCatalog
        .map((entry) => ({
          value: entry.modelId,
          label: modelLabel(entry),
          description: entry.modelId,
        }))
        .sort((a, b) => a.label.localeCompare(b.label)),
    [modelCatalog],
  );

  if (loading) return <Spinner />;
  if (!defaultConfig || !timing) {
    return <Alert type="error">{error ?? "Unable to load game configuration."}</Alert>;
  }

  const selectedModelId = (power: string) =>
    modelSelections[power] ?? defaultConfig.powers[power].modelId;

  async function handleSubmit() {
    setSubmitting(true);
    setError(null);
    try {
      const powers: Record<string, Partial<PowerSelection>> = {};
      for (const power of POWERS) {
        const override: Partial<PowerSelection> = {};
        const modelId = selectedModelId(power);
        if (modelId !== defaultConfig!.powers[power].modelId) {
          const entry = modelCatalog.find((candidate) => candidate.modelId === modelId)!;
          override.provider = entry.provider;
          override.modelId = modelId;
        }
        if (promptOverrides[power]?.trim()) {
          override.promptOverride = promptOverrides[power].trim();
        }
        if (Object.keys(override).length > 0) {
          powers[power] = override;
        }
      }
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
          </Alert>
        )}

        <Container header={<Header variant="h2">Powers</Header>}>
          <Table
            columnDefinitions={[
              { id: "power", header: "Power", cell: (item) => item.power },
              {
                id: "model",
                header: "Model",
                cell: (item) => (
                  <Select
                    selectedOption={{
                      value: selectedModelId(item.power),
                      label: modelDisplayName(selectedModelId(item.power)),
                    }}
                    options={modelOptions}
                    onChange={({ detail }) =>
                      setModelSelections((prev) => ({
                        ...prev,
                        [item.power]: detail.selectedOption.value!,
                      }))
                    }
                    ariaLabel={`Model for ${item.power}`}
                    expandToViewport
                  />
                ),
              },
              {
                id: "override",
                header: "Persona prompt override (optional)",
                cell: (item) => (
                  <Textarea
                    value={promptOverrides[item.power] ?? ""}
                    onChange={({ detail }) =>
                      setPromptOverrides((prev) => ({ ...prev, [item.power]: detail.value }))
                    }
                    rows={1}
                  />
                ),
              },
            ]}
            items={POWERS.map((power) => ({ power }))}
            variant="embedded"
          />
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
