// Exports a game's map as an animated WebP (full map height, 1200 px) from a frames JSON file
// written by `python -m scripts.export_game_frames`.
//
// Usage: npm run export:animation -- --frames frames.json --output game.webp [--seconds 1.2]

import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";

import { Resvg } from "@resvg/resvg-js";
import { JSDOM } from "jsdom";
import sharp from "sharp";

import type { Frame } from "../src/api";
import { outlineColor, prepareReplayMapTemplate, renderReplayMapSvg } from "../src/components/replayMapSvg";
import { POWER_COLORS } from "../src/replayMapData";
import { buildAnimationFrames, type AnimationFrame } from "../src/replayAnimation";

const HEIGHT = 1200;
const BANNER_HEIGHT = 64;
const SCORE_WIDTH = 330;
const SCORE_TITLE_HEIGHT = 62;
const SCORE_ROW_HEIGHT = 44;
// The map's own sea colour, so any margin beside the map blends in.
const SEA_COLOR = "#8AADC7";
// The first and last pictures are held longer so the start and the outcome are readable.
const END_HOLD_FACTOR = 2.5;
const FONT_OPTIONS = {
  fontDirs: ["/usr/share/fonts", "/usr/local/share/fonts", `${process.env.HOME ?? ""}/.fonts`],
  defaultFontFamily: "DejaVu Sans",
};

function installDomGlobals() {
  const { window } = new JSDOM("");
  Object.assign(globalThis, {
    DOMParser: window.DOMParser,
    XMLSerializer: window.XMLSerializer,
    document: window.document,
  });
}

function escapeXml(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function bannerPng(label: string, width: number): Buffer {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${BANNER_HEIGHT}">
<rect width="${width}" height="${BANNER_HEIGHT}" fill="#1f2937" fill-opacity="0.6"/>
<text x="28" y="${BANNER_HEIGHT / 2}" fill="#ffffff" font-family="DejaVu Sans, sans-serif" font-size="32" font-weight="700" dominant-baseline="central">${escapeXml(label)}</text>
</svg>`;
  return new Resvg(svg, { font: FONT_OPTIONS }).render().asPng();
}

/** Supply centres per power, largest first; eliminated powers stay listed with 0. */
function scorePng(supplyCenters: Record<string, string[]>): { png: Buffer; height: number } {
  const powers = new Set([...Object.keys(POWER_COLORS), ...Object.keys(supplyCenters)]);
  const scores = [...powers]
    .map((power): [string, string[]] => [power, supplyCenters[power] ?? []])
    .sort(([leftPower, left], [rightPower, right]) => right.length - left.length || leftPower.localeCompare(rightPower));
  const height = SCORE_TITLE_HEIGHT + scores.length * SCORE_ROW_HEIGHT + 12;
  const rows = scores
    .map(([power, territories], index) => {
      const y = SCORE_TITLE_HEIGHT + index * SCORE_ROW_HEIGHT + SCORE_ROW_HEIGHT / 2;
      const fill = POWER_COLORS[power]?.background ?? "#4b5563";
      const name = power.charAt(0) + power.slice(1).toLowerCase();
      return `<circle cx="44" cy="${y}" r="13" fill="${fill}" stroke="${outlineColor(fill)}" stroke-width="1.5"/>
<text x="72" y="${y}" fill="#ffffff" font-size="28" dominant-baseline="central">${escapeXml(name)}</text>
<text x="${SCORE_WIDTH - 28}" y="${y}" fill="#ffffff" font-size="28" font-weight="700" text-anchor="end" dominant-baseline="central">${territories.length}</text>`;
    })
    .join("\n");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${SCORE_WIDTH}" height="${height}" font-family="DejaVu Sans, sans-serif">
<rect width="${SCORE_WIDTH}" height="${height}" fill="#1f2937" fill-opacity="0.6"/>
<text x="28" y="34" fill="#ffffff" font-size="26" font-weight="700" dominant-baseline="central">Supply centres</text>
${rows}
</svg>`;
  return { png: new Resvg(svg, { font: FONT_OPTIONS }).render().asPng(), height };
}

async function composePicture(picture: AnimationFrame, svgMarkup: string): Promise<Buffer> {
  const map = new Resvg(svgMarkup, { fitTo: { mode: "height", value: HEIGHT }, font: FONT_OPTIONS }).render();
  const score = scorePng(picture.board.supplyCenters);
  return sharp({ create: { width: map.width, height: HEIGHT, channels: 4, background: SEA_COLOR } })
    .composite([
      { input: map.asPng(), left: 0, top: Math.round((HEIGHT - map.height) / 2) },
      { input: bannerPng(picture.label, Math.round(map.width * 0.6)), left: 0, top: 0 },
      // Flush in the top-right corner, over the grey of north-east Russia.
      { input: score.png, left: map.width - SCORE_WIDTH, top: 0 },
    ])
    .png()
    .toBuffer();
}

function loadFrames(path: string): Frame[] {
  const items: unknown = JSON.parse(readFileSync(path, "utf8"));
  if (!Array.isArray(items)) throw new Error(`${path} must contain a JSON array of frames`);
  return items.map((item: Record<string, unknown>) => ({
    sequence: String(item.sequence ?? String(item.SK ?? "").replace("FRAME#", "")),
    type: String(item.type),
    phase: String(item.phase),
    timestamp: String(item.timestamp ?? ""),
    payload: (item.payload ?? {}) as Frame["payload"],
  }));
}

async function main() {
  const { values } = parseArgs({
    options: {
      frames: { type: "string" },
      output: { type: "string", default: "game-animation.webp" },
      seconds: { type: "string", default: "1.2" },
    },
  });
  if (!values.frames) throw new Error("--frames <frames.json> is required");
  const seconds = Number(values.seconds);
  if (!(seconds > 0)) throw new Error("--seconds must be a positive number");

  const pictures = buildAnimationFrames(loadFrames(values.frames));
  if (pictures.length === 0) throw new Error("No BOARD_STATE frames found; nothing to animate");

  installDomGlobals();
  const template = prepareReplayMapTemplate(readFileSync(new URL("../src/assets/diplomacy.svg", import.meta.url), "utf8"));

  const pngs: Buffer[] = [];
  for (const picture of pictures) {
    const { svgMarkup } = renderReplayMapSvg(
      picture.board,
      template,
      picture.orders,
      picture.dislodged,
      picture.adjustments,
    );
    pngs.push(await composePicture(picture, svgMarkup));
  }

  const delay = pictures.map((_, index) =>
    Math.round(seconds * 1000 * (index === 0 || index === pictures.length - 1 ? END_HOLD_FACTOR : 1)),
  );
  await sharp(pngs, { join: { across: 1, animated: true } })
    .webp({ loop: 0, delay, quality: 80 })
    .toFile(values.output);
  const { width, height } = await sharp(pngs[0]).metadata();
  console.log(`wrote ${values.output} (${pictures.length} pictures, ${width}x${height})`);
}

main().catch((error: unknown) => {
  console.error(error instanceof Error ? error.message : error);
  process.exitCode = 1;
});
