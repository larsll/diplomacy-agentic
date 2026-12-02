import { useEffect, useState } from "react";
import Tabs from "@cloudscape-design/components/tabs";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Divider from "@cloudscape-design/components/divider";

import type { Frame } from "../api";
import { PowerBadge } from "./powerBadge";
import { degradeReasonLabel } from "../degradeReasons";
import { formatOrder, groupFramesByTab, str, strArray, type TurnTabId } from "./replayFrameHelpers";

export function NarrationCard({
  payload,
}: {
  payload: Record<string, unknown>;
}) {
  const overview = str(payload, "overview");
  const countries = (Array.isArray(payload["countries"])
    ? (payload["countries"] as Record<string, unknown>[])
    : []
  ).filter((entry) => entry != null && typeof entry === "object");
  const opportunities = strArray(payload, "opportunities");
  const summary = str(payload, "summary");

  if (!overview && countries.length === 0 && !summary) {
    return <Box>(no narration)</Box>;
  }

  return (
    <SpaceBetween size="m">
      {overview ? (
        <Box>
          <i>{overview}</i>
        </Box>
      ) : null}
      {countries.length > 0 ? (
        <SpaceBetween size="xs">
          {countries.map((entry, index) => (
            <Box key={index}>
              <PowerBadge power={String(entry["power"] ?? "")} />{" "}
              <i>{String(entry["note"] ?? "")}</i>
            </Box>
          ))}
        </SpaceBetween>
      ) : null}
      {opportunities.length > 0 ? (
        <Box>
          <b>Watch next:</b>
          <ul style={{ margin: "4px 0 0 16px" }}>
            {opportunities.map((opportunity, index) => (
              <li key={index}>{opportunity}</li>
            ))}
          </ul>
        </Box>
      ) : null}
      {summary ? <Box color="text-body-secondary">{summary}</Box> : null}
    </SpaceBetween>
  );
}

export function FrameLine({
  frame,
  showPowerBadge = true,
}: {
  frame: Frame;
  showPowerBadge?: boolean;
}) {
  const payload = frame.payload as Record<string, unknown>;
  switch (frame.type) {
    case "DEGRADED_EVENT": {
      if (str(payload, "fallback") === "SALVAGE") {
        const salvaged =
          (payload.orders as {
            type: string;
            location: string;
            destination?: string;
            unitType?: string;
            source?: string;
          }[]) ?? [];
        const rejected =
          (payload.rejected as {
            order: {
              type: string;
              location: string;
              destination?: string;
              unitType?: string;
              source?: string;
            };
            reason: string;
          }[]) ?? [];
        return (
          <SpaceBetween size="xxs">
            <Box>
              <PowerBadge power={str(payload, "power")} /> salvaged{" "}
              {salvaged.length} order(s):{" "}
              {salvaged.map((order) => formatOrder(order)).join("; ")}
            </Box>
            {rejected.length > 0 && (
              <Alert type="warning">
                {rejected.map(({ order, reason }, i) => (
                  <div key={i}>
                    {formatOrder(order)} — {reason}
                  </div>
                ))}
              </Alert>
            )}
          </SpaceBetween>
        );
      }
      return (
        <Alert type="warning">
          {str(payload, "power")} degraded ({str(payload, "reason")}:{" "}
          {degradeReasonLabel(str(payload, "reason"))}) — fallback:{" "}
          {str(payload, "fallback")}
          {payload.detail ? `: ${str(payload, "detail")}` : ""}
        </Alert>
      );
    }
    case "MESSAGE":
      return (
        <Box>
          <PowerBadge power={str(payload, "from")} /> →{" "}
          <PowerBadge power={str(payload, "to")} /> {str(payload, "body")}
        </Box>
      );
    case "NEGOTIATION_READY":
      return (
        <Box color="text-body-secondary">
          <PowerBadge power={str(payload, "power")} /> is done negotiating this
          round (via {str(payload, "via")})
        </Box>
      );
    case "NEGOTIATION_PASS":
      return (
        <Box color="text-body-secondary">
          <PowerBadge power={str(payload, "power")} /> sent no message and did not end negotiation
          this round
        </Box>
      );
    case "ORDER_SUBMITTED": {
      const orders =
        (payload.orders as {
          type: string;
          location: string;
          destination?: string;
          unitType?: string;
          source?: string;
        }[]) ?? [];
      return (
        <Box>
          <PowerBadge power={str(payload, "power")} />{" "}
          {orders.length > 0
            ? orders.map((order) => formatOrder(order)).join("; ")
            : str(payload, "blockedReason") === "NO_FREE_HOME_CENTER"
              ? `cannot build (${str(payload, "requiredCount") || "?"} owed): every home supply center is occupied`
              : "submitted no orders"}
        </Box>
      );
    }
    case "NARRATION":
      return <NarrationCard payload={payload} />;
    case "DIARY_ENTRY":
      return (
        <SpaceBetween size="xxs">
          <Box color="text-body-secondary">
            {showPowerBadge ? (
              <PowerBadge power={str(payload, "power")} />
            ) : null}{" "}
            {str(payload, "summary")}
          </Box>
          {str(payload, "plan") ? (
            <Box color="text-body-secondary">
              <i>Plan: {str(payload, "plan")}</i>
            </Box>
          ) : null}
        </SpaceBetween>
      );
    case "ELIMINATION":
      return (
        <Alert type="error">
          Eliminated: {strArray(payload, "powers").join(", ")}
        </Alert>
      );
    case "GAME_END":
      return (
        <Alert type="success">
          Game end ({str(payload, "reason")}) — winner(s):{" "}
          {strArray(payload, "winners").join(", ")}
        </Alert>
      );
    case "ABORTED":
      return <Alert type="warning">Aborted — {str(payload, "reason")}</Alert>;
    case "GAME_ABORTED": {
      const failures = Array.isArray(payload.failures)
        ? payload.failures.map((failure: { stage?: string; reason?: string }) =>
            `${failure.stage ?? "?"}: ${failure.reason ?? "?"}`,
          )
        : [];
      return (
        <Alert type="error">
          Game aborted — {str(payload, "power")} was immobilized for{" "}
          {str(payload, "consecutiveSeasons")} consecutive season(s) (last: {str(payload, "season")}
          {failures.length > 0 ? `; ${failures.join(", ")}` : ""})
        </Alert>
      );
    }
    case "BUDGET_STOPPED":
      return (
        <Alert type="warning">
          Budget reached (${str(payload, "totalSpendUsd")} of ${str(payload, "maxSpendUsd")})
        </Alert>
      );
    case "BOARD_STATE":
    case "MODEL_ATTEMPT":
      return null;
    case "RESOLUTION": {
      const outcomes =
        (frame.payload as unknown as {
          type: string;
          location: string;
          destination?: string;
          unitType?: string;
          source?: string;
          power: string;
          result: string;
        }[]) ?? [];
      if (outcomes.length === 0) return null;
      return (
        <SpaceBetween size="xxs">
          {outcomes.map((outcome, index) => (
            <Box key={index} color="text-body-secondary">
              <PowerBadge power={outcome.power} /> {formatOrder(outcome)} —{" "}
              {outcome.result}
            </Box>
          ))}
        </SpaceBetween>
      );
    }
    default:
      return (
        <Box>
          [{frame.type}] {JSON.stringify(payload)}
        </Box>
      );
  }
}

export function FrameList({
  frames,
  showPowerBadge = true,
}: {
  frames: Frame[];
  showPowerBadge?: boolean;
}) {
  return (
    <SpaceBetween size="xs">
      {frames.length === 0 ? (
        <Box>No frames.</Box>
      ) : (
        frames.map((frame) => (
          <FrameLine
            key={frame.sequence}
            frame={frame}
            showPowerBadge={showPowerBadge}
          />
        ))
      )}
    </SpaceBetween>
  );
}

/**
 * Renders each power's diary entries grouped by power, with a Cloudscape
 * `Divider` between powers so the boundaries are visually distinct (issue #90).
 */
function DiaryList({ frames }: { frames: Frame[] }) {
  if (frames.length === 0) return <Box>No frames.</Box>;
  const powers = Array.from(new Set(frames.map((frame) => str(frame.payload as Record<string, unknown>, "power"))));
  return (
    <SpaceBetween size="s">
      {powers.map((power, index) => (
        <div key={power || index}>
          <Divider>
            <PowerBadge power={power} />
          </Divider>
          <FrameList
            frames={frames.filter(
              (frame) => str(frame.payload as Record<string, unknown>, "power") === power,
            )}
            showPowerBadge={false}
          />
        </div>
      ))}
    </SpaceBetween>
  );
}

/**
 * Renders negotiation frames grouped by round, with a labeled Cloudscape `Divider`
 * before each round so it's clear which message belongs to which round (issue #90).
 */
function NegotiationRounds({ frames }: { frames: Frame[] }) {
  if (frames.length === 0) return <Box>No frames.</Box>;
  const rounds = Array.from(
    new Set(
      frames
        .map((frame) => (frame.payload as { round?: unknown } | undefined)?.round)
        .filter((round): round is number | string => round != null),
    ),
  ).sort((a, b) => Number(a) - Number(b));
  const hasRounds = rounds.length > 0;
  const groupFrames = (round: number | string | undefined) =>
    frames.filter(
      (frame) => (frame.payload as { round?: unknown } | undefined)?.round === round,
    );
  // Frames without a round (e.g. a degraded negotiation turn) must still be shown.
  const unrounded = frames.filter(
    (frame) => (frame.payload as { round?: unknown } | undefined)?.round == null,
  );
  return (
    <SpaceBetween size="s">
      {hasRounds
        ? rounds.map((round) => (
            <div key={round}>
              <Divider>Round {round}</Divider>
              <FrameList frames={groupFrames(round)} />
            </div>
          ))
        : (
          <>
            <FrameList frames={frames} />
          </>
        )}
      {hasRounds && unrounded.length > 0 && (
        <div>
          <Divider>No round</Divider>
          <FrameList frames={unrounded} />
        </div>
      )}
    </SpaceBetween>
  );
}

/**
 * Groups a phase's frames into the five standard detail tabs (Diaries, Narrator,
 * Negotiations, Orders, Adjudication) using the shared stage-to-tab mapping and
 * renders them with a Cloudscape `Tabs` component. Diaries and the narrator feed
 * are separate tabs (issue #90); negotiation rounds are surfaced as labeled
 * dividers so they're visually distinct. Empty tabs are omitted; when nothing is
 * present an explicit "No frames" state is shown.
 *
 * Shared between the live and completed views so both present identical detail.
 */
export function FrameTabs({
  frames,
  onActiveTabChange,
  selectedTab: controlledTab,
  onSelectedTabChange,
}: {
  frames: Frame[];
  onActiveTabChange?: (tab: TurnTabId | null) => void;
  /** Lets the parent own the tab choice (e.g. to step through tabs from outside). */
  selectedTab?: TurnTabId | null;
  onSelectedTabChange?: (tab: TurnTabId) => void;
}) {
  const [ownTab, setOwnTab] = useState<TurnTabId | null>(null);
  const selectedTab = onSelectedTabChange ? (controlledTab ?? null) : ownTab;
  const setSelectedTab = onSelectedTabChange ?? setOwnTab;
  const byTab = groupFramesByTab(frames);

  const tabs = [
    {
      id: "diaries" as const,
      label: "Diaries",
      content: <DiaryList frames={byTab.diaries} />,
    },
    {
      id: "narrator" as const,
      label: "Narrator",
      content: <FrameList frames={byTab.narrator} />,
    },
    {
      id: "negotiations" as const,
      label: "Negotiations",
      content: <NegotiationRounds frames={byTab.negotiations} />,
    },
    {
      id: "orders" as const,
      label: "Orders",
      content: <FrameList frames={byTab.orders} />,
    },
    {
      id: "cleanup" as const,
      label: "Adjudication",
      content: <FrameList frames={byTab.cleanup} />,
    },
  ];
  const activeTabs = tabs.filter((tab) => byTab[tab.id].length > 0);

  // The user's choice persists across turns while the tab exists; otherwise the first tab shows.
  const activeTabId = activeTabs.find((tab) => tab.id === selectedTab)?.id ?? activeTabs[0]?.id ?? null;
  useEffect(() => {
    onActiveTabChange?.(activeTabId);
  }, [activeTabId, onActiveTabChange]);

  if (activeTabs.length === 0) {
    return <Box>No frames.</Box>;
  }
  return (
    <Tabs
      tabs={activeTabs}
      activeTabId={activeTabId ?? undefined}
      onChange={({ detail }) => setSelectedTab(detail.activeTabId as TurnTabId)}
    />
  );
}
