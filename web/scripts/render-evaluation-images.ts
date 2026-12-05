// Rasterises the evaluation blog images: every SVG written by `python -m scripts.evaluation_images`
// becomes a 1200 px wide PNG, and the Spring 1901 opening position is drawn with the Replay map.
//
// Usage: npm run export:evaluation-images -- --svg-dir /tmp/evaluation-svg --output-dir ../docs/evaluation/tables

import { mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { parseArgs } from "node:util";

import { Resvg } from "@resvg/resvg-js";
import { JSDOM } from "jsdom";

import { prepareReplayMapTemplate, renderReplayMapSvg, type BoardPayload } from "../src/components/replayMapSvg";

const IMAGE_WIDTH = 1200;
const FONT_OPTIONS = {
  fontDirs: ["/usr/share/fonts", "/usr/local/share/fonts", `${process.env.HOME ?? ""}/.fonts`],
  defaultFontFamily: "DejaVu Sans",
};

const OPENING_BOARD: BoardPayload = {
  phase: "1901-SPRING-MOVEMENT",
  units: [
    { power: "AUSTRIA", type: "ARMY", location: "Budapest" },
    { power: "AUSTRIA", type: "ARMY", location: "Vienna" },
    { power: "AUSTRIA", type: "FLEET", location: "Trieste Coast" },
    { power: "ENGLAND", type: "ARMY", location: "Liverpool" },
    { power: "ENGLAND", type: "FLEET", location: "Edinburgh Coast" },
    { power: "ENGLAND", type: "FLEET", location: "London Coast" },
    { power: "FRANCE", type: "ARMY", location: "Marseilles" },
    { power: "FRANCE", type: "ARMY", location: "Paris" },
    { power: "FRANCE", type: "FLEET", location: "Brest Coast" },
    { power: "GERMANY", type: "ARMY", location: "Berlin" },
    { power: "GERMANY", type: "ARMY", location: "Munich" },
    { power: "GERMANY", type: "FLEET", location: "Kiel Coast" },
    { power: "ITALY", type: "ARMY", location: "Rome" },
    { power: "ITALY", type: "ARMY", location: "Venice" },
    { power: "ITALY", type: "FLEET", location: "Naples Coast" },
    { power: "RUSSIA", type: "ARMY", location: "Moscow" },
    { power: "RUSSIA", type: "ARMY", location: "Warsaw" },
    { power: "RUSSIA", type: "FLEET", location: "Sevastopol Coast" },
    { power: "RUSSIA", type: "FLEET", location: "St. Petersburg South Coast" },
    { power: "TURKEY", type: "ARMY", location: "Constantinople" },
    { power: "TURKEY", type: "FLEET", location: "Ankara Coast" },
    { power: "TURKEY", type: "FLEET", location: "Smyrna Coast" },
  ],
  supplyCenters: {
    AUSTRIA: ["Budapest", "Trieste", "Vienna"],
    ENGLAND: ["Edinburgh", "Liverpool", "London"],
    FRANCE: ["Brest", "Marseilles", "Paris"],
    GERMANY: ["Berlin", "Kiel", "Munich"],
    ITALY: ["Naples", "Rome", "Venice"],
    RUSSIA: ["Moscow", "Sevastopol", "St. Petersburg", "Warsaw"],
    TURKEY: ["Ankara", "Constantinople", "Smyrna"],
  },
};

function toPng(svg: string | Buffer, background?: string): Buffer {
  return new Resvg(svg, { fitTo: { mode: "width", value: IMAGE_WIDTH }, background, font: FONT_OPTIONS })
    .render()
    .asPng();
}

function installDomGlobals() {
  const { window } = new JSDOM("");
  Object.assign(globalThis, {
    DOMParser: window.DOMParser,
    XMLSerializer: window.XMLSerializer,
    document: window.document,
  });
}

function main() {
  const { values } = parseArgs({
    options: { "svg-dir": { type: "string" }, "output-dir": { type: "string" } },
  });
  const svgDir = values["svg-dir"];
  const outputDir = values["output-dir"];
  if (!svgDir || !outputDir) throw new Error("Usage: --svg-dir <dir> --output-dir <dir>");
  mkdirSync(outputDir, { recursive: true });

  for (const file of readdirSync(svgDir).filter((name) => name.endsWith(".svg"))) {
    const target = join(outputDir, file.replace(/\.svg$/, ".png"));
    writeFileSync(target, toPng(readFileSync(join(svgDir, file)), "#ffffff"));
    console.log("wrote", target);
  }

  installDomGlobals();
  const template = prepareReplayMapTemplate(readFileSync(join(import.meta.dirname, "../src/assets/diplomacy.svg"), "utf8"));
  const map = renderReplayMapSvg(OPENING_BOARD, template);
  if (map.missing.length > 0) throw new Error(`Unplaced on map: ${map.missing.join(", ")}`);
  const mapTarget = join(outputDir, "game-1901-spring.png");
  writeFileSync(mapTarget, toPng(map.svgMarkup));
  console.log("wrote", mapTarget);
}

main();
