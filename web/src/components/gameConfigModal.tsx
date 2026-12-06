import { useMemo } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Grid from "@cloudscape-design/components/grid";
import Header from "@cloudscape-design/components/header";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";

import type { GameConfig, ModelCatalogEntry, ProviderStatus } from "../api";
import { findCatalogEntry, modelLabel, providerLabel, reasoningLabel } from "../api";

interface GameConfigModalProps {
  visible: boolean;
  onClose: () => void;
  config: GameConfig | null;
  modelCatalog: ModelCatalogEntry[];
  providers?: ProviderStatus[];
}

/**
 * A read-only view of a game's resolved configuration, sourced from
 * `GameDetail.resolvedConfig` (not from the current global defaults). This is
 * intentionally a plain inspection modal: no editing, no calls to the
 * creation endpoints, and it never blocks or mutates the viewer that opened it.
 *
 * The modal is keyboard-dismissable (Escape), closes on overlay click and the
 * X button, and Cloudscape's Modal handles focus management — including
 * returning focus to the invoking control — natively.
 */
export default function GameConfigModal({
  visible,
  onClose,
  config,
  modelCatalog,
  providers,
}: GameConfigModalProps) {
  const powerRows = useMemo(() => {
    if (!config) return [];
    return Object.entries(config.powers).map(([power, selection]) => {
      const entry = findCatalogEntry(modelCatalog, selection);
      // The saved model identity is the authoritative fallback when catalog metadata is
      // missing (see issue #119 acceptance criteria); keep the provider so it stays unambiguous.
      return {
        key: power,
        power,
        label: entry
          ? modelLabel(entry, providers)
          : `${selection.modelId} - ${providerLabel(selection.provider, providers)}`,
        additionalInstructions: selection.additionalInstructions ?? selection.promptOverride,
        memoryWindowYears: selection.memoryWindowYears,
        reasoning: selection.reasoningLevel
          ? reasoningLabel(entry, selection.reasoningLevel)
          : undefined,
      };
    });
  }, [config, modelCatalog, providers]);

  return (
    <Modal
      visible={visible}
      onDismiss={onClose}
      closeAriaLabel="Close game configuration"
      size="large"
      header={<Header variant="h2">Game configuration</Header>}
      footer={
        <Box float="right">
          <Button onClick={onClose} variant="primary">
            Close
          </Button>
        </Box>
      }
    >
      {!config ? (
        <Box color="text-body-secondary">
          The saved configuration for this game could not be loaded. We never
          substitute current defaults for a game's historical configuration.
        </Box>
      ) : (
        <SpaceBetween size="m">
          <Container header={<Header variant="h3">Powers and models</Header>}>
            <SpaceBetween size="s">
              {powerRows.map((row) => (
                <div key={row.key}>
                  <b>{row.power}</b>: {row.label}
                  {row.reasoning && (
                    <Box color="text-body-secondary" fontSize="body-s" padding="xxs">
                      Thinking: {row.reasoning}
                    </Box>
                  )}
                  {row.memoryWindowYears !== undefined ? (
                    <Box color="text-body-secondary" fontSize="body-s" padding="xxs">
                      Memory window: {row.memoryWindowYears} earlier game years
                    </Box>
                  ) : null}
                  {row.additionalInstructions ? (
                    <Box color="text-body-secondary" fontSize="body-s" padding="xxs">
                      Additional instructions: {row.additionalInstructions}
                    </Box>
                  ) : null}
                </div>
              ))}
            </SpaceBetween>
          </Container>

          <Grid gridDefinition={[{ colspan: 6 }, { colspan: 6 }]}>
            <Container header={<Header variant="h3">Timing</Header>}>
              <SpaceBetween size="xs">
                <Box>Max negotiation rounds: {config.timing.maxNegotiationRounds}</Box>
                <Box>Max messages per agent per round: {config.timing.maxMessagesPerAgentPerRound}</Box>
                <Box>Order retry limit: {config.timing.orderRetryLimit}</Box>
                <Box>Model call timeout (s): {config.timing.modelCallTimeoutSeconds}</Box>
                <Box>Max game turns: {config.timing.maxGameTurns}</Box>
                {config.timing.maxImmobilizedSeasons !== undefined && (
                  <Box>
                    Max immobilized seasons:{" "}
                    {config.timing.maxImmobilizedSeasons === 0
                      ? "disabled"
                      : config.timing.maxImmobilizedSeasons}
                  </Box>
                )}
              </SpaceBetween>
            </Container>

            <Container header={<Header variant="h3">Budget and prompt version</Header>}>
              <SpaceBetween size="xs">
                <Box>Max spend: ${config.budget.maxSpendUsd}</Box>
                <Box>Prompt version: {config.promptVersion} (set by the system)</Box>
              </SpaceBetween>
            </Container>
          </Grid>
        </SpaceBetween>
      )}
    </Modal>
  );
}
