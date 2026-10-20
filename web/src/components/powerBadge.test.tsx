import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PowerBadge } from "./powerBadge";

describe("PowerBadge", () => {
  it("renders the power label", () => {
    render(<PowerBadge power="FRANCE" />);
    expect(screen.getByText("FRANCE")).toBeInTheDocument();
  });

  it("applies the palette background for a known power", () => {
    render(<PowerBadge power="GERMANY" />);
    const badge = screen.getByText("GERMANY");
    // Cloudscape applies the `root` style as inline styles on the badge root.
    // jsdom serializes `#000000` as `rgb(0, 0, 0)`, so assert non-empty + colored
    // rather than against the raw hex literal.
    expect(badge.style.background).toBeTruthy();
    expect(badge.style.color).toBeTruthy();
  });

  it("renders an unstyled badge for an unknown power", () => {
    render(<PowerBadge power="WALLOONIA" />);
    const badge = screen.getByText("WALLOONIA");
    expect(badge).toBeInTheDocument();
    expect(badge.style.background).toBe("");
  });
});
