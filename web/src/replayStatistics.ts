import type { Frame } from "./api";

export interface OrderStatistics {
  power: string;
  offensive: number;
  defensive: number;
  unknown: number;
  lowComplexity: number;
  mediumComplexity: number;
  highComplexity: number;
  moved: number;
  held: number;
  bounced: number;
  dislodged: number;
  supportGiven: number;
  supportCut: number;
  convoySucceeded: number;
  convoyDisrupted: number;
  other: number;
  invalid: number;
  degraded: number;
}

function emptyOrderStatistics(power: string): OrderStatistics {
  return {
    power,
    offensive: 0,
    defensive: 0,
    unknown: 0,
    lowComplexity: 0,
    mediumComplexity: 0,
    highComplexity: 0,
    moved: 0,
    held: 0,
    bounced: 0,
    dislodged: 0,
    supportGiven: 0,
    supportCut: 0,
    convoySucceeded: 0,
    convoyDisrupted: 0,
    other: 0,
    invalid: 0,
    degraded: 0,
  };
}

function isAdjustmentOrder(value: unknown): boolean {
  if (!value || typeof value !== "object") return false;
  const order = value as Record<string, unknown>;
  return order.type === "BUILD" || order.type === "DISBAND" || order.type === "WAIVE";
}

// DEGRADED_EVENT stages that concern a power's orders (see cdk/lib/orchestration-stack.ts).
const ORDER_STAGES = new Set(["ORDERS", "RETREATS", "BUILDS"]);

export function summarizeOrderStatistics(
  frames: Frame[],
  powers: string[],
): OrderStatistics[] {
  const byPower = Object.fromEntries(
    powers.map((power) => [power, emptyOrderStatistics(power)]),
  ) as Record<string, OrderStatistics>;
  const statisticFor = (power: unknown) => {
    if (typeof power !== "string") return undefined;
    return (byPower[power] ??= emptyOrderStatistics(power));
  };

  for (const frame of frames) {
    if (frame.type === "RESOLUTION" && Array.isArray(frame.payload)) {
      for (const outcome of frame.payload) {
        if (!outcome || typeof outcome !== "object") continue;
        const value = outcome as Record<string, unknown>;
        if (isAdjustmentOrder(value)) continue;
        const statistic = statisticFor(value.power);
        if (!statistic) continue;

        switch (value.classification) {
          case "OFFENSIVE":
            statistic.offensive += 1;
            break;
          case "DEFENSIVE":
            statistic.defensive += 1;
            break;
          default:
            statistic.unknown += 1;
        }

        switch (value.complexity) {
          case "LOW":
            statistic.lowComplexity += 1;
            break;
          case "MEDIUM":
            statistic.mediumComplexity += 1;
            break;
          case "HIGH":
            statistic.highComplexity += 1;
        }

        const result = typeof value.result === "string" ? value.result : "";
        if (result === "succeeded") statistic.moved += 1;
        else if (result === "held") statistic.held += 1;
        else if (result.startsWith("bounced")) statistic.bounced += 1;
        else if (result.startsWith("dislodged")) statistic.dislodged += 1;
        else if (result === "support given") statistic.supportGiven += 1;
        else if (result === "support cut") statistic.supportCut += 1;
        else if (result === "convoy succeeded") statistic.convoySucceeded += 1;
        else if (result === "convoy disrupted") statistic.convoyDisrupted += 1;
        else statistic.other += 1;
      }
    }

    if (frame.type === "DEGRADED_EVENT") {
      const payload = frame.payload as Record<string, unknown>;
      if (!ORDER_STAGES.has(payload.stage as string)) continue;
      // Only powers that issued orders get a row; the narrator and other actors never do.
      const statistic = typeof payload.power === "string" ? byPower[payload.power] : undefined;
      if (!statistic) continue;
      statistic.degraded += 1;
      if (Array.isArray(payload.rejected)) {
        statistic.invalid += payload.rejected.filter(
          (entry) =>
            !entry ||
            typeof entry !== "object" ||
            !isAdjustmentOrder((entry as { order?: unknown }).order),
        ).length;
      }
    }
  }

  return Object.values(byPower).sort((left, right) => left.power.localeCompare(right.power));
}