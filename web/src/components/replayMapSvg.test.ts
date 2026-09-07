import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { prepareReplayMapTemplate, renderReplayMapSvg, type BoardPayload } from "./replayMapSvg";

const THIS_DIR = dirname(fileURLToPath(import.meta.url));
const FIXTURES_DIR = join(THIS_DIR, "__fixtures__");
const SVG_TEMPLATE = readFileSync(join(THIS_DIR, "../assets/diplomacy.svg"), "utf8");
const TEMPLATE = prepareReplayMapTemplate(SVG_TEMPLATE);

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

const COASTAL_BOARD: BoardPayload = {
  phase: "1904-FALL-MOVEMENT",
  units: [
    { power: "FRANCE", type: "ARMY", location: "Paris" },
    { power: "FRANCE", type: "FLEET", location: "Spain North Coast" },
    { power: "GERMANY", type: "ARMY", location: "Munich" },
    { power: "ITALY", type: "FLEET", location: "Tyrrhenian Sea" },
    { power: "RUSSIA", type: "FLEET", location: "Gulf of Bothnia" },
    { power: "RUSSIA", type: "FLEET", location: "St. Petersburg North Coast" },
    { power: "TURKEY", type: "FLEET", location: "Bulgaria South Coast" },
    { power: "TURKEY", type: "FLEET", location: "Constantinople Coast" },
  ],
  supplyCenters: {
    FRANCE: ["Brest", "Marseilles", "Paris", "Spain"],
    GERMANY: ["Berlin", "Kiel", "Munich"],
    ITALY: ["Naples", "Rome", "Venice"],
    RUSSIA: ["Moscow", "Sevastopol", "St. Petersburg", "Warsaw"],
    TURKEY: ["Ankara", "Bulgaria", "Constantinople", "Smyrna"],
  },
};

describe("renderReplayMapSvg", () => {
  it("matches the checked-in opening board golden image", () => {
    expectGoldenSvg("replay-map-opening.svg", OPENING_BOARD);
  });

  it("matches the checked-in coastal board golden image", () => {
    expectGoldenSvg("replay-map-coastal.svg", COASTAL_BOARD);
  });

  it("reports unplaced units and strips executable SVG content", () => {
    const hostileTemplate = prepareReplayMapTemplate(
      '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><a href="javascript:alert(1)">x</a><g id="A_PAR" onclick="alert(1)"><circle cx="10" cy="20" r="1"/></g><g id="PAR_SC"><path fill="#000000" d="M0 0h1v1H0z"/></g><style>@import url(https://example.com)</style></svg>',
    );

    const rendered = renderReplayMapSvg(
      {
        phase: "1901-SPRING-MOVEMENT",
        units: [
          { power: "FRANCE", type: "ARMY", location: "Paris" },
          { power: "FRANCE", type: "ARMY", location: "Atlantis" },
        ],
        supplyCenters: { FRANCE: ["Paris"] },
      },
      hostileTemplate,
    );

    expect(rendered.missing).toEqual(["ARMY Atlantis"]);
    expect(rendered.svgMarkup).not.toContain("<script");
    expect(rendered.svgMarkup).not.toContain("javascript:");
    expect(rendered.svgMarkup).not.toContain("onclick=");
    expect(rendered.svgMarkup).not.toContain("@import");
  });
});

function expectGoldenSvg(name: string, board: BoardPayload) {
  const rendered = renderReplayMapSvg(board, TEMPLATE);
  const actual = normalizeSvg(rendered.svgMarkup);
  const fixturePath = join(FIXTURES_DIR, name);

  if (process.env.UPDATE_GOLDENS === "1") {
    mkdirSync(FIXTURES_DIR, { recursive: true });
    writeFileSync(fixturePath, `${actual}\n`);
  }

  expect(rendered.missing).toEqual([]);
  expect(actual).toBe(normalizeSvg(readFileSync(fixturePath, "utf8")));
}

function normalizeSvg(svg: string): string {
  return svg.replace(/\r\n/g, "\n").trim();
}
