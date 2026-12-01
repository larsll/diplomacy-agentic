import createWrapper from "@cloudscape-design/components/test-utils/dom";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BoardPayload } from "./replayMapSvg";

const SVG_TEMPLATE = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../assets/diplomacy.svg"), "utf8");

const BOARD: BoardPayload = {
  phase: "1901-SPRING-MOVEMENT",
  units: [{ power: "FRANCE", type: "ARMY", location: "Paris" }],
  supplyCenters: { FRANCE: ["Paris"] },
};

const fetchMock = vi.fn();

function okResponse() {
  return { ok: true, status: 200, text: () => Promise.resolve(SVG_TEMPLATE) };
}

// The SVG template is cached at module level, so every test loads a fresh copy of the component.
async function loadReplayMap() {
  vi.resetModules();
  return (await import("./ReplayMap")).default;
}

describe("ReplayMap", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  // RTL's auto-cleanup only registers when vitest `globals` is on, so unmount explicitly.
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("renders nothing, and does not complain, while there is no board", async () => {
    fetchMock.mockResolvedValue(okResponse());
    const ReplayMap = await loadReplayMap();

    const { container } = render(<ReplayMap board={undefined} />);

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("shows a loading status until the map arrives, then the rendered map", async () => {
    let resolveFetch: (value: unknown) => void = () => undefined;
    fetchMock.mockReturnValue(new Promise((resolve) => (resolveFetch = resolve)));
    const ReplayMap = await loadReplayMap();

    const { container } = render(<ReplayMap board={BOARD} />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading map…");
    expect(container.querySelector("svg")).toBeNull();

    resolveFetch(okResponse());

    await waitFor(() => expect(container.querySelector("svg")).not.toBeNull());
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByText(/Unplaced on map/)).not.toBeInTheDocument();
  });

  it("reports the HTTP status when the map cannot be fetched", async () => {
    fetchMock.mockResolvedValue({ ok: false, status: 500, text: () => Promise.resolve("") });
    const ReplayMap = await loadReplayMap();

    render(<ReplayMap board={BOARD} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Unable to load diplomacy map: 500");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("falls back to a generic message for a failure that is not an Error", async () => {
    fetchMock.mockRejectedValue("offline");
    const ReplayMap = await loadReplayMap();

    render(<ReplayMap board={BOARD} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Unable to load diplomacy map.");
  });

  it("retries the download on the next mount after a failure", async () => {
    fetchMock.mockResolvedValueOnce({ ok: false, status: 503, text: () => Promise.resolve("") });
    fetchMock.mockResolvedValueOnce(okResponse());
    const ReplayMap = await loadReplayMap();

    const first = render(<ReplayMap board={BOARD} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("503");
    first.unmount();

    const second = render(<ReplayMap board={BOARD} />);

    await waitFor(() => expect(second.container.querySelector("svg")).not.toBeNull());
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("downloads the template once and serves later mounts from the cache", async () => {
    fetchMock.mockResolvedValue(okResponse());
    const ReplayMap = await loadReplayMap();

    const first = render(<ReplayMap board={BOARD} />);
    await waitFor(() => expect(first.container.querySelector("svg")).not.toBeNull());
    first.unmount();

    const second = render(<ReplayMap board={BOARD} />);

    await waitFor(() => expect(second.container.querySelector("svg")).not.toBeNull());
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("lists units whose territory is not on the map", async () => {
    fetchMock.mockResolvedValue(okResponse());
    const ReplayMap = await loadReplayMap();
    const board: BoardPayload = {
      ...BOARD,
      units: [...BOARD.units, { power: "ENGLAND", type: "FLEET", location: "Atlantis" }],
    };

    render(<ReplayMap board={board} />);

    expect(await screen.findByText(/Unplaced on map:/)).toHaveTextContent("Atlantis");
  });

  it("opens and closes the map legend", async () => {
    fetchMock.mockResolvedValue(okResponse());
    const ReplayMap = await loadReplayMap();

    render(<ReplayMap board={BOARD} />);
    await userEvent.click(await screen.findByRole("button", { name: "Map legend" }));

    const modal = createWrapper(document.body).findModal()!;
    await waitFor(() => expect(modal.isVisible()).toBe(true));

    await userEvent.click(screen.getByRole("button", { name: "Close map legend" }));
    await waitFor(() => expect(modal.isVisible()).toBe(false));
  });
});
