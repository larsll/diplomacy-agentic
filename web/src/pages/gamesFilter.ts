import type { PropertyFilterQuery, PropertyFilterToken } from "@cloudscape-design/collection-hooks";

import type { GameSummary } from "../api";

export function matchesToken(item: GameSummary, token: PropertyFilterToken): boolean {
  const key = token.propertyKey;
  const operator = token.operator;
  const value = token.value;

  // Free-text token (no property key): fuzzy match across the display fields.
  if (!key) {
    const haystack = [item.gameId, item.status, item.createdAt, item.stats?.endReason ?? ""]
      .join(" ")
      .toLowerCase();
    return haystack.includes(String(value).toLowerCase());
  }

  if (key === "status") {
    const values: string[] = Array.isArray(value) ? value : [value as string];
    const matched = values.includes(item.status);
    return operator === "!=" ? !matched : matched;
  }

  if (key === "endReason") {
    const text = (item.stats?.endReason ?? "").toLowerCase();
    const needle = String(value).toLowerCase();
    if (operator === ":") return text.includes(needle);
    if (operator === "!=") return !text.includes(needle);
    return text === needle;
  }

  if (key === "turns" || key === "frames") {
    const actual = key === "turns" ? item.stats?.turnCount : item.stats?.frameCount;
    if (actual == null) return false;
    const target = Number(value);
    if (!Number.isFinite(target)) return true;
    switch (operator) {
      case "=": return actual === target;
      case "!=": return actual !== target;
      case ">": return actual > target;
      case ">=": return actual >= target;
      case "<": return actual < target;
      case "<=": return actual <= target;
      default: return true;
    }
  }

  if (key === "spend") {
    const actual = item.totalSpendUsd;
    const target = Number(value);
    if (!Number.isFinite(target)) return true;
    switch (operator) {
      case "=": return actual === target;
      case "!=": return actual !== target;
      case ">": return actual > target;
      case ">=": return actual >= target;
      case "<": return actual < target;
      case "<=": return actual <= target;
      default: return true;
    }
  }

  if (key === "createdAt") {
    const actual = new Date(item.createdAt).getTime();
    const target = new Date(value as string).getTime();
    if (Number.isNaN(target)) return true;
    switch (operator) {
      case ">": return actual > target;
      case ">=": return actual >= target;
      case "<": return actual < target;
      case "<=": return actual <= target;
      default: return true;
    }
  }

  return true;
}

/** Combines the query's tokens with the "and"/"or" operation the user picked. */
export function matchesQuery(item: GameSummary, query: PropertyFilterQuery): boolean {
  if (query.tokens.length === 0) return true;
  const matches = (token: PropertyFilterToken) => matchesToken(item, token);
  return query.operation === "or" ? query.tokens.some(matches) : query.tokens.every(matches);
}
