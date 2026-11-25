import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import MapLegendModal from "./mapLegendModal";
import { renderLegendSampleSvg } from "./replayMapSvg";

describe("MapLegendModal", () => {
  afterEach(() => {
    cleanup();
  });

  it("lists every order and unit marking with a drawn sample", () => {
    render(<MapLegendModal visible onClose={() => {}} />);
    const dialog = screen.getByRole("dialog");
    for (const title of ["Move", "Support a move", "Support a hold (defensive)", "Convoy", "Hold", "Dislodged"]) {
      expect(dialog).toHaveTextContent(title);
    }
    const samples = [...dialog.querySelectorAll("svg")].filter((svg) => svg.getAttribute("viewBox") === "0 0 120 30");
    expect(samples).toHaveLength(6);
  });

  it("closes from the close button", async () => {
    const onClose = vi.fn();
    render(<MapLegendModal visible onClose={onClose} />);
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalled();
  });
});

describe("renderLegendSampleSvg", () => {
  it("draws the head each order type is identified by", () => {
    const move = renderLegendSampleSvg("move");
    expect(move).toContain("<polygon");
    expect(move).not.toContain("stroke-dasharray");

    const supportMove = renderLegendSampleSvg("supportMove");
    expect(supportMove).toContain("<polygon");
    expect(supportMove).toContain("stroke-dasharray");

    // A square head has four corners; an arrowhead has three.
    const squarePoints = /<polygon[^>]*points="([^"]+)"/.exec(renderLegendSampleSvg("supportHold"))?.[1];
    expect(squarePoints?.split(" ")).toHaveLength(4);
    const arrowPoints = /<polygon[^>]*points="([^"]+)"/.exec(supportMove)?.[1];
    expect(arrowPoints?.split(" ")).toHaveLength(3);

    const convoy = renderLegendSampleSvg("convoy");
    expect(convoy).toContain("<circle");
    expect(convoy).not.toContain("<polygon");
  });

  it("marks held and dislodged units", () => {
    expect(renderLegendSampleSvg("hold")).toContain('stroke-dasharray="5 3"');
    expect(renderLegendSampleSvg("dislodged")).toContain("url(#LEGEND_STRIPES)");
  });
});
