import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { PowerBadge, PowerModelProvider } from "./powerBadge";

describe("PowerBadge", () => {
  // This repo does not enable vitest `globals`, so RTL's automatic cleanup hook
  // never registers — call `cleanup()` explicitly (same pattern as
  // `web/src/pages/LiveView.test.tsx`).
  afterEach(() => {
    cleanup();
  });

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

  it("has no tooltip when no provider is present", () => {
    render(<PowerBadge power="FRANCE" />);
    const badge = screen.getByText("FRANCE");
    expect(badge.getAttribute("title")).toBeNull();
    expect(badge.getAttribute("aria-label")).toBeNull();
  });

  it("surfaces the model label from PowerModelProvider (issue #119)", () => {
    render(
      <PowerModelProvider
        resolve={(power) => (power === "FRANCE" ? "Claude Sonnet 5 - Bedrock Runtime" : undefined)}
      >
        <PowerBadge power="FRANCE" />
        <PowerBadge power="GERMANY" />
      </PowerModelProvider>,
    );
    const withTooltip = screen.getByLabelText("FRANCE — Claude Sonnet 5 - Bedrock Runtime");
    expect(withTooltip.getAttribute("title")).toBe("Claude Sonnet 5 - Bedrock Runtime");
    // Keyboard + assistive-tech accessible (not mouse-only hover).
    expect(withTooltip.getAttribute("tabindex")).toBe("0");
    // Powers without a model assignment get no tooltip — find the one that has
    // no aria-label among the GERMANY badges.
    const germanyNoTooltip = screen
      .getAllByText("GERMANY")
      .find((element) => element.getAttribute("title") === null);
    expect(germanyNoTooltip?.getAttribute("aria-label")).toBeNull();
  });

  it("prefers the explicit `tooltip` prop over the provider", () => {
    render(
      <PowerModelProvider resolve={() => "from-context"}>
        <PowerBadge power="ITALY" tooltip="explicit-override" />
      </PowerModelProvider>,
    );
    expect(screen.getByTitle("explicit-override")).toHaveAttribute(
      "aria-label",
      "ITALY — explicit-override",
    );
  });

  it("falls back to the saved model id when the catalog doesn't know it", () => {
    render(
      <PowerModelProvider resolve={(power) => (power === "RUSSIA" ? "qwen.qwen3-32b" : undefined)}>
        <PowerBadge power="RUSSIA" />
      </PowerModelProvider>,
    );
    expect(screen.getByTitle("qwen.qwen3-32b")).toHaveAttribute("aria-label", "RUSSIA — qwen.qwen3-32b");
  });
});
