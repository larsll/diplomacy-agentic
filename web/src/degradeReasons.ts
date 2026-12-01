// Reason codes written on DEGRADED_EVENT frames (see docs/architecture/data-model.md) with a
// plain-language explanation, so a viewer can tell what went wrong without knowing the codes.
export const DEGRADE_REASON_LABELS: Record<string, string> = {
  TIMEOUT: "the model did not answer in time",
  MALFORMED_OUTPUT: "the model did not return a usable result",
  ILLEGAL_ORDER: "the submitted orders broke the rules",
  AGENT_BUSY: "the agent was still handling another request",
  UNEXPECTED_ERROR: "the turn failed for an internal reason",
  PROVIDER_NOT_CONFIGURED: "no API key is configured for the model provider",
  PROVIDER_AUTH_FAILED: "the model provider rejected the API key",
  PROVIDER_POLICY_VIOLATION: "the model provider refused the request",
};

// Reasons the Scoreboard shows in their own column; every other reason is counted as "Other".
export const COMPLIANCE_REASONS = ["ILLEGAL_ORDER", "MALFORMED_OUTPUT", "TIMEOUT"] as const;

export function degradeReasonLabel(reason: string): string {
  return DEGRADE_REASON_LABELS[reason] ?? reason;
}
