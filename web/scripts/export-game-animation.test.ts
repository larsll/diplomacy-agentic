import { execFile } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";

import sharp from "sharp";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const run = promisify(execFile);
// Vitest runs from the web/ package directory.
const WEB_DIR = process.cwd();
const SCRIPT = join(WEB_DIR, "scripts", "export-game-animation.ts");

interface CliResult {
  code: number;
  stdout: string;
  stderr: string;
}

// Runs the real CLI, exactly as `npm run export:animation` does, but through node + tsx.
async function runCli(...args: string[]): Promise<CliResult> {
  try {
    const { stdout, stderr } = await run(process.execPath, ["--import", "tsx", SCRIPT, ...args], {
      cwd: WEB_DIR,
    });
    return { code: 0, stdout, stderr };
  } catch (error) {
    const failure = error as { code?: number; stdout?: string; stderr?: string };
    return { code: failure.code ?? 1, stdout: failure.stdout ?? "", stderr: failure.stderr ?? "" };
  }
}

function boardFrame(sequence: string, phase: string, location: string) {
  return {
    sequence,
    type: "BOARD_STATE",
    phase,
    timestamp: "2026-09-01T00:00:00Z",
    payload: {
      phase,
      units: [{ power: "FRANCE", type: "ARMY", location }],
      supplyCenters: { FRANCE: ["Paris"] },
    },
  };
}

describe("export-game-animation CLI", () => {
  let dir: string;
  const file = (name: string) => join(dir, name);

  beforeAll(() => {
    dir = mkdtempSync(join(tmpdir(), "export-animation-"));
  });

  afterAll(() => {
    rmSync(dir, { recursive: true, force: true });
  });

  it("requires --frames", async () => {
    const result = await runCli("--output", file("never.webp"));

    expect(result.code).toBe(1);
    expect(result.stderr).toContain("--frames <frames.json> is required");
  });

  it.each(["0", "-1", "soon"])("rejects --seconds %s", async (seconds) => {
    writeFileSync(file("frames.json"), "[]");

    const result = await runCli("--frames", file("frames.json"), `--seconds=${seconds}`);

    expect(result.code).toBe(1);
    expect(result.stderr).toContain("--seconds must be a positive number");
  });

  it("rejects a frames file that is not a JSON array", async () => {
    writeFileSync(file("object.json"), "{}");

    const result = await runCli("--frames", file("object.json"));

    expect(result.code).toBe(1);
    expect(result.stderr).toContain("must contain a JSON array of frames");
  });

  it("refuses to animate a game with no board states", async () => {
    writeFileSync(file("no-boards.json"), JSON.stringify([{ sequence: "1", type: "MESSAGE", phase: "1901-SPRING-MOVEMENT" }]));
    const output = file("none.webp");

    const result = await runCli("--frames", file("no-boards.json"), "--output", output);

    expect(result.code).toBe(1);
    expect(result.stderr).toContain("No BOARD_STATE frames found");
    await expect(sharp(output).metadata()).rejects.toThrow();
  });

  it(
    "writes an animated WebP with one page per picture",
    async () => {
      // DynamoDB-style items (SK instead of sequence) must not break the export.
      const frames = [
        boardFrame("000001", "1901-SPRING-MOVEMENT", "Paris"),
        { ...boardFrame("", "1901-FALL-MOVEMENT", "Burgundy"), sequence: undefined, SK: "FRAME#000002" },
      ];
      writeFileSync(file("frames.json"), JSON.stringify(frames));
      const output = file("game.webp");

      const result = await runCli("--frames", file("frames.json"), "--output", output, "--seconds", "0.5");

      expect(result.stderr).toBe("");
      expect(result.code).toBe(0);
      expect(result.stdout).toMatch(/^wrote .+game\.webp \(2 pictures, \d+x1200\)/);
      const meta = await sharp(output, { pages: -1 }).metadata();
      expect(meta.format).toBe("webp");
      expect(meta.pages).toBe(2);
      expect(meta.pageHeight).toBe(1200);
      // First and last pictures are held 2.5x longer than the base delay.
      expect(meta.delay).toEqual([1250, 1250]);
    },
    120_000,
  );
});
