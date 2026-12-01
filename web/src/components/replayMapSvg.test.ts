import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { Resvg } from "@resvg/resvg-js";
import { PNG } from "pngjs";
import pixelmatch from "pixelmatch";
import { describe, expect, it } from "vitest";

import { ARMY_MARKERS, FLEET_MARKERS, POWER_COLORS, SUPPLY_CENTER_MARKERS } from "../replayMapData";
import type { MapOrder, UnitRef } from "./replayMapOrders";
import { prepareReplayMapTemplate, renderReplayMapSvg, type BoardPayload } from "./replayMapSvg";

// Per-pixel colour tolerance, and how many pixels may differ at all. The structural tests below
// are the primary check; these snapshots only catch what they cannot see (stacking, palette,
// layout) and must tolerate anti-aliasing differences between fonts and rasterisers. CI runners
// differ from a local render by up to ~400 pixels (0 locally); recolouring one power moves ~1600.
const PIXEL_DIFF_THRESHOLD = 0.05;
const MAX_DIFF_PIXELS = 1000;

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

describe("renderReplayMapSvg structure", () => {
  // The primary rendering check. The PNG snapshots below are a coarse second line: font and
  // rasteriser differences force them to tolerate hundreds of pixels, which is more than a missing
  // unit letter or supply-center tint changes.
  it("draws every unit once, with its letter, power colour and marker position", () => {
    const { svgMarkup, missing } = renderReplayMapSvg(OPENING_BOARD, TEMPLATE);

    expect(missing).toEqual([]);
    const drawn = drawnUnits(svgMarkup);
    expect(drawn).toHaveLength(OPENING_BOARD.units.length);
    for (const unit of OPENING_BOARD.units) {
      const found = drawn.filter((item) => item.power === unit.power && item.location === unit.location);
      expect(found).toHaveLength(1);
      expect(found[0]).toMatchObject({
        letter: unit.type === "ARMY" ? "A" : "F",
        fill: POWER_COLORS[unit.power].background,
        ...unitPoint(unit),
      });
    }
  });

  it("tints exactly the owned supply centers with their owner's colour", () => {
    for (const board of [OPENING_BOARD, COASTAL_BOARD]) {
      renderReplayMapSvg(board, TEMPLATE);

      const owner = new Map(
        Object.entries(board.supplyCenters).flatMap(([power, centers]) =>
          centers.map((center) => [center, power] as const),
        ),
      );
      for (const [center, markerId] of Object.entries(SUPPLY_CENTER_MARKERS)) {
        const [primary] = TEMPLATE.scFills[markerId];
        const power = owner.get(center);
        expect(primary.node.getAttribute("fill"), `${center} in ${board.phase}`).toBe(
          power ? POWER_COLORS[power].background : primary.originalFill,
        );
      }
      expect(owner.size).toBeGreaterThan(0);
    }
  });

  it("draws one arrow per order, from its unit to its target, in the owner's colour", () => {
    const { svgMarkup } = renderReplayMapSvg(ORDERS_BOARD, TEMPLATE, ORDERS);

    const arrows = drawnOrders(svgMarkup);
    const expected: [string, string, string, string, string, string][] = [
      // type, power, tail marker, target marker, head, (second tail for convoys)
      ["MOVE", "FRANCE", "A_PAR", "A_BUR", "arrow", ""],
      ["SUPPORT", "FRANCE", "A_MAR", "A_BUR", "arrow", ""],
      ["MOVE", "GERMANY", "A_MUN", "A_BUR", "arrow", ""],
      ["MOVE", "GERMANY", "F_KIE", "F_DEN", "arrow", ""],
      ["CONVOY_MOVE", "ENGLAND", "A_LVP", "A_NWY", "arrow", ""],
      ["CONVOY_TRANSPORT", "ENGLAND", "F_NTH", "A_NWY", "circle", "A_LVP"],
      ["MOVE", "RUSSIA", "A_MOS", "A_LVN", "arrow", ""],
      ["SUPPORT", "RUSSIA", "A_WAR", "A_LVN", "arrow", ""],
      // Support for a hold points at the held unit with a square head.
      ["SUPPORT", "TURKEY", "A_CON", "A_ANK", "square", ""],
    ];
    expect(arrows.map((arrow) => [arrow.type, arrow.stroke])).toEqual(
      expected.map(([type, power]) => [type, POWER_COLORS[power].background]),
    );
    arrows.forEach((arrow, index) => {
      const [type, , tailMarker, targetMarker, head, convoyOrigin] = expected[index];
      const label = `${type} ${tailMarker}→${targetMarker}`;
      const tail = TEMPLATE.unitPositions[tailMarker];
      const target = TEMPLATE.unitPositions[targetMarker];

      expect(arrow.head, label).toBe(head);
      expect(arrow.tail, label).toEqual(convoyOrigin ? TEMPLATE.unitPositions[convoyOrigin] : tail);
      // The head stops short of the target's disc, on the straight line from the unit to it.
      const reach = head === "arrow" ? 15 : 20;
      expect(distance(arrow.anchor, target), label).toBeCloseTo(reach, 0);
      expect(distance(tail, arrow.anchor) + distance(arrow.anchor, target), label).toBeCloseTo(
        distance(tail, target),
        0,
      );
      if (convoyOrigin) expect(arrow.waypoint, label).toEqual(tail);
    });
  });

  it("draws a support for a hold differently from a support for a move", () => {
    const supports = (destination: string) =>
      drawnOrders(
        renderReplayMapSvg(ORDERS_BOARD, TEMPLATE, [
          { type: "SUPPORT", location: "Marseilles", source: "Paris", destination, power: "FRANCE" },
        ]).svgMarkup,
      )[0].head;

    expect(supports("Burgundy")).toBe("arrow");
    expect(supports("Paris")).toBe("square");
  });
});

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

type Point = { x: number; y: number };

function unitPoint(unit: { type: string; location: string }): Point {
  const markerId = unit.type === "ARMY" ? ARMY_MARKERS[unit.location] : FLEET_MARKERS[unit.location];
  return TEMPLATE.unitPositions[markerId];
}

function distance(left: Point, right: Point): number {
  return Math.hypot(left.x - right.x, left.y - right.y);
}

function overlayOf(svgMarkup: string, selector: string): Element[] {
  const document = new DOMParser().parseFromString(svgMarkup, "image/svg+xml");
  return [...document.querySelectorAll(selector)];
}

function drawnUnits(svgMarkup: string) {
  return overlayOf(svgMarkup, "#REPLAY_UNITS > g").map((group) => {
    const [, power, , location] = /^(\w+) ([AF]) at (.+)$/.exec(group.querySelector("title")?.textContent ?? "") ?? [];
    const [, x, y] = /translate\(([\d.-]+) ([\d.-]+)\)/.exec(group.getAttribute("transform") ?? "") ?? [];
    return {
      power,
      location,
      letter: group.querySelector("text")?.textContent,
      fill: group.querySelector("circle")?.getAttribute("fill"),
      x: Number(x),
      y: Number(y),
    };
  });
}

// One entry per order arrow (the darker outline copy under each one carries no data-order-type).
// `anchor` is the head's tip (arrow), centre (square) or centre (circle); `tail` is where the
// first line starts and `waypoint` where it ends, which only differs from the arrow's own tail for
// convoys, whose first line runs from the convoyed army to the fleet.
function drawnOrders(svgMarkup: string) {
  const number = (element: Element | undefined, name: string) => Number(element?.getAttribute(name));
  return overlayOf(svgMarkup, "#REPLAY_ORDERS > g[data-order-type]").map((node) => {
    const [first] = [...node.querySelectorAll("line")];
    const polygon = node.querySelector("polygon");
    const circle = node.querySelector("circle");
    const corners = (polygon?.getAttribute("points") ?? "")
      .split(" ")
      .map((pair) => pair.split(",").map(Number))
      .filter((pair) => pair.length === 2);
    let head: "arrow" | "square" | "circle";
    let anchor: Point;
    if (circle) {
      head = "circle";
      anchor = { x: number(circle, "cx"), y: number(circle, "cy") };
    } else if (corners.length === 4) {
      head = "square";
      anchor = {
        x: corners.reduce((sum, [x]) => sum + x, 0) / 4,
        y: corners.reduce((sum, [, y]) => sum + y, 0) / 4,
      };
    } else {
      head = "arrow";
      anchor = { x: corners[0][0], y: corners[0][1] };
    }
    return {
      type: node.getAttribute("data-order-type"),
      stroke: node.getAttribute("stroke"),
      head,
      anchor,
      tail: { x: number(first, "x1"), y: number(first, "y1") },
      waypoint: { x: number(first, "x2"), y: number(first, "y2") },
    };
  });
}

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
  if (process.env.UPDATE_SNAPSHOTS === "1") {
    mkdirSync(FIXTURES_DIR, { recursive: true });
    writeFileSync(fixturePath, actualPng);
    return;
  }
  // A missing fixture is a failure, never a silent re-baseline.
  expect(existsSync(fixturePath), `missing fixture ${name}; run with UPDATE_SNAPSHOTS=1 to create it`).toBe(true);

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
  expect(diffPixels, `${name} differs in ${diffPixels} pixels`).toBeLessThanOrEqual(MAX_DIFF_PIXELS);
}
