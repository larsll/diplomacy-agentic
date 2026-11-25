import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { Resvg } from "@resvg/resvg-js";
import { PNG } from "pngjs";
import pixelmatch from "pixelmatch";
import { describe, expect, it } from "vitest";

// Tolerance for rasterized pixel diffs: small enough to catch real rendering regressions, large
// enough to tolerate minor anti-aliasing/font differences between environments.
const PIXEL_DIFF_THRESHOLD = 0.05;
const MAX_DIFF_PIXEL_FRACTION = 0.002;

import type { MapOrder, UnitRef } from "./replayMapOrders";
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

const ORDERS_BOARD: BoardPayload = {
  ...OPENING_BOARD,
  units: [...OPENING_BOARD.units, { power: "ENGLAND", type: "FLEET", location: "North Sea" }],
};

const ORDERS: MapOrder[] = [
  { type: "MOVE", location: "Paris", destination: "Burgundy", power: "FRANCE" },
  { type: "SUPPORT", location: "Marseilles", source: "Paris", destination: "Burgundy", power: "FRANCE" },
  { type: "MOVE", location: "Munich", destination: "Burgundy", power: "GERMANY" },
  { type: "MOVE", location: "Kiel Coast", destination: "Denmark", power: "GERMANY", unitType: "FLEET" },
  { type: "CONVOY_MOVE", location: "Liverpool", destination: "Norway", power: "ENGLAND" },
  { type: "CONVOY_TRANSPORT", location: "North Sea", source: "Liverpool", destination: "Norway", power: "ENGLAND" },
  { type: "HOLD", location: "Rome", power: "ITALY" },
  { type: "MOVE", location: "Moscow", destination: "Livonia", power: "RUSSIA" },
  { type: "SUPPORT", location: "Warsaw", source: "Moscow", destination: "Livonia", power: "RUSSIA" },
  { type: "SUPPORT", location: "Constantinople", source: "Ankara Coast", power: "TURKEY" },
];

const DISLODGED: UnitRef[] = [
  { power: "FRANCE", location: "Marseilles" },
  { power: "TURKEY", location: "Smyrna Coast" },
];

describe("renderReplayMapSvg", () => {
  it("matches the checked-in opening board snapshot", () => {
    expectSnapshot("replay-map-opening.png", OPENING_BOARD);
  });

  it("matches the checked-in coastal board snapshot", () => {
    expectSnapshot("replay-map-coastal.png", COASTAL_BOARD);
  });

  it("matches the checked-in order arrows snapshot", () => {
    expectSnapshot("replay-map-orders.png", ORDERS_BOARD, ORDERS, DISLODGED);
  });

  it("draws one element per placeable order and skips unplaceable ones", () => {
    const rendered = renderReplayMapSvg(ORDERS_BOARD, TEMPLATE, [
      ...ORDERS,
      { type: "MOVE", location: "Paris", destination: "Atlantis", power: "FRANCE" },
    ]);
    const types = [...rendered.svgMarkup.matchAll(/data-order-type="(\w+)"/g)].map((match) => match[1]);
    expect(types).toEqual(ORDERS.filter((order) => order.type !== "HOLD").map((order) => order.type));
    const striped = renderReplayMapSvg(ORDERS_BOARD, TEMPLATE, ORDERS, DISLODGED).svgMarkup;
    expect(striped.match(/fill="url\(#REPLAY_STRIPES_\w+\)"/g)).toHaveLength(2);
    expect(striped.match(/<pattern id="REPLAY_STRIPES_/g)).toHaveLength(2);
    // Holds dash the unit's own outline rather than adding a ring.
    expect(rendered.svgMarkup.match(/<circle[^>]*stroke-dasharray="5 3"/g)).toHaveLength(1);
    expect(renderReplayMapSvg(OPENING_BOARD, TEMPLATE).svgMarkup).not.toContain("REPLAY_ORDERS");
  });

  it("draws a dislodged unit under, and offset from, the unit that took its place", () => {
    const board: BoardPayload = {
      phase: "1901-FALL-RETREAT",
      units: [
        { power: "FRANCE", type: "ARMY", location: "Paris" },
        { power: "GERMANY", type: "ARMY", location: "Paris" },
      ],
      supplyCenters: {},
    };
    const { svgMarkup } = renderReplayMapSvg(board, TEMPLATE, [], [{ power: "FRANCE", location: "Paris" }]);
    const translates = [...svgMarkup.matchAll(/<g transform="translate\(([\d.-]+) ([\d.-]+)\)"><title>(\w+) /g)];

    expect(translates.map((match) => match[3])).toEqual(["FRANCE", "GERMANY"]);
    const [france, germany] = translates.map((match) => [Number(match[1]), Number(match[2])]);
    expect(france[0]).toBeLessThan(germany[0]);
    expect(france[1]).toBeLessThan(germany[1]);
  });

  it("draws a disbanded unit 75% transparent and a built unit with an aura", () => {
    const board: BoardPayload = {
      phase: "1901-WINTER-ADJUSTMENT",
      units: [
        { power: "FRANCE", type: "ARMY", location: "Paris" },
        { power: "GERMANY", type: "ARMY", location: "Berlin" },
      ],
      supplyCenters: {},
    };
    const { svgMarkup } = renderReplayMapSvg(board, TEMPLATE, [], [], {
      built: [{ power: "GERMANY", location: "Berlin" }],
      disbanded: [{ power: "FRANCE", location: "Paris" }],
    });
    const unitMarkup = (power: string) =>
      svgMarkup
        .split("<title>")
        .find((part) => part.startsWith(`${power} `))!
        .split("<title>")[0];
    const france = unitMarkup("FRANCE");
    const germany = unitMarkup("GERMANY");

    expect(svgMarkup).toContain('opacity="0.25"><title>FRANCE');
    expect(svgMarkup).not.toContain('opacity="0.25"><title>GERMANY');
    expect(france).not.toContain('fill="none"');
    expect(france).toContain(">A</text>");
    expect(germany).toContain('fill="#fde047"');
    expect(germany).not.toContain("<line");
    expect(germany).toContain(">A</text>");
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

function expectSnapshot(name: string, board: BoardPayload, orders: MapOrder[] = [], dislodged: UnitRef[] = []) {
  const rendered = renderReplayMapSvg(board, TEMPLATE, orders, dislodged);
  expect(rendered.missing).toEqual([]);

  // resvg's default font auto-detection (loadSystemFonts) does not pick up the
  // system font directory in some environments (e.g. CI/devcontainer fontconfig
  // quirks), so pass the known font directories explicitly to render <text>.
  const actualPng = new Resvg(rendered.svgMarkup, {
    fitTo: { mode: "width", value: 1152 },
    font: {
      fontDirs: [
        "/usr/share/fonts",
        "/usr/local/share/fonts",
        `${process.env.HOME ?? ""}/.fonts`,
      ],
    },
  })
    .render()
    .asPng();

  const fixturePath = join(FIXTURES_DIR, name);
  if (process.env.UPDATE_SNAPSHOTS === "1" || !existsSync(fixturePath)) {
    mkdirSync(FIXTURES_DIR, { recursive: true });
    writeFileSync(fixturePath, actualPng);
    return;
  }

  const expected = PNG.sync.read(readFileSync(fixturePath));
  const actual = PNG.sync.read(Buffer.from(actualPng));
  const { width, height } = expected;
  expect(actual.width).toBe(width);
  expect(actual.height).toBe(height);

  const diff = new PNG({ width, height });
  const diffPixels = pixelmatch(
    expected.data,
    actual.data,
    diff.data,
    width,
    height,
    { threshold: PIXEL_DIFF_THRESHOLD },
  );
  const maxAllowed = Math.floor(width * height * MAX_DIFF_PIXEL_FRACTION);
  expect(diffPixels).toBeLessThanOrEqual(maxAllowed);
}
