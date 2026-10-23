import createWrapper from "@cloudscape-design/components/test-utils/dom";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { Frame } from "../api";
import RetryStatisticsPanel from "./retryStatisticsPanel";

afterEach(cleanup);

function attempt(requestId: string, invocationId: string, power: string): Frame {
  return {
    sequence: invocationId, type: "MODEL_ATTEMPT", phase: "1901-SPRING-MOVEMENT",
    timestamp: "2026-10-23T00:00:00Z",
    payload: { requestId, invocationId, power, modelId: "actual-model" },
  };
}

describe("RetryStatisticsPanel", () => {
  it("shows unavailable for unmeasured games rather than a zero rate", () => {
    render(<RetryStatisticsPanel frames={[]} powers={["FRANCE"]} />);
    expect(screen.getByText(/Unavailable — no retry telemetry/)).toBeInTheDocument();
    expect(screen.queryByText("0.0%")).not.toBeInTheDocument();
  });

  it("renders shared-model totals, a request-based rate, and separate power attribution", () => {
    const { container } = render(<RetryStatisticsPanel
      frames={[
        attempt("france", "1", "FRANCE"), attempt("france", "2", "FRANCE"),
        attempt("france", "3", "FRANCE"), attempt("england", "4", "ENGLAND"),
      ]}
      powers={["FRANCE", "ENGLAND", "GERMANY"]}
    />);
    const [models, powers] = createWrapper(container).findAllTables();
    expect(models.findRows()).toHaveLength(1);
    expect(models.findBodyCell(1, 1)?.getElement().textContent).toBe("actual-model");
    expect(models.findBodyCell(1, 2)?.getElement().textContent).toBe("ENGLAND, FRANCE");
    expect(models.findBodyCell(1, 3)?.getElement().textContent).toBe("2");
    expect(models.findBodyCell(1, 4)?.getElement().textContent).toBe("2");
    expect(models.findBodyCell(1, 5)?.getElement().textContent).toBe("1");
    expect(models.findBodyCell(1, 6)?.getElement().textContent).toBe("50.0%");
    expect(powers.findRows()).toHaveLength(2);
    expect(screen.getByText(/Unavailable \(no measured attempts\): GERMANY/)).toBeInTheDocument();
    expect(screen.getByText(/all measured logical requests/)).toBeInTheDocument();
  });

  it("displays a measured no-retry request as zero, resolving the observed model through the catalog", () => {
    render(<RetryStatisticsPanel frames={[attempt("france", "1", "FRANCE")]}
      modelCatalog={[{
        modelId: "actual-model", displayName: "Observed model", provider: "bedrock-runtime",
        inputPricePer1k: 0, outputPricePer1k: 0,
      }]}
    />);
    expect(screen.getAllByText("Observed model - Bedrock Runtime")).toHaveLength(2);
    expect(screen.getAllByText("0.0%")).toHaveLength(2);
  });
});
