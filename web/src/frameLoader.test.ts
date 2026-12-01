import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Frame } from "./api";
import { getFrames } from "./api";
import { MAX_FRAMES, loadFrames, mergeFrames } from "./frameLoader";

vi.mock("./api", () => ({ getFrames: vi.fn() }));

function frame(sequence: string, type = "NEGOTIATION_MESSAGE"): Frame {
  return { sequence, type, phase: "1901-SPRING-NEGOTIATION", timestamp: "2026-09-23T00:00:00Z", payload: {} };
}

describe("loadFrames", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("follows every cursor, reporting the frames loaded so far after each page", async () => {
    vi.mocked(getFrames)
      .mockResolvedValueOnce({ frames: [frame("1")], nextCursor: "c1" })
      .mockResolvedValueOnce({ frames: [frame("2")], nextCursor: undefined });
    const seen: number[] = [];

    const loaded = await loadFrames("g", { cursor: "start", onPage: (frames) => seen.push(frames.length) });

    expect(loaded.frames.map((item) => item.sequence)).toEqual(["1", "2"]);
    expect(loaded.truncated).toBe(false);
    expect(seen).toEqual([1, 2]);
    expect(vi.mocked(getFrames).mock.calls).toEqual([["g", "start"], ["g", "c1"]]);
  });

  it("stops at the frame limit and says the result is truncated", async () => {
    vi.mocked(getFrames).mockImplementation(async () => ({
      frames: Array.from({ length: MAX_FRAMES / 2 }, (_, index) => frame(String(index))),
      nextCursor: "more",
    }));

    const loaded = await loadFrames("g");

    expect(getFrames).toHaveBeenCalledTimes(2);
    expect(loaded.truncated).toBe(true);
  });

  it("is not truncated when the last page ends exactly at the limit", async () => {
    vi.mocked(getFrames).mockResolvedValue({
      frames: Array.from({ length: MAX_FRAMES }, (_, index) => frame(String(index))),
      nextCursor: undefined,
    });

    expect((await loadFrames("g")).truncated).toBe(false);
  });

  it("stops without reporting pages once cancelled", async () => {
    vi.mocked(getFrames).mockResolvedValue({ frames: [frame("1")], nextCursor: "c1" });
    const onPage = vi.fn();

    await loadFrames("g", { isCancelled: () => true, onPage });

    expect(onPage).not.toHaveBeenCalled();
    expect(getFrames).toHaveBeenCalledTimes(1);
  });
});

describe("mergeFrames", () => {
  it("replaces frames it already holds and appends the new ones", () => {
    const merged = mergeFrames([frame("1"), frame("2")], [frame("2", "EDITED"), frame("3")]);

    expect(merged.map((item) => [item.sequence, item.type])).toEqual([
      ["1", "NEGOTIATION_MESSAGE"],
      ["2", "EDITED"],
      ["3", "NEGOTIATION_MESSAGE"],
    ]);
  });

  it("returns the same array when there is nothing to add", () => {
    const existing = [frame("1")];
    expect(mergeFrames(existing, [])).toBe(existing);
  });
});
