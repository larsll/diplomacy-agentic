import { ARMY_MARKERS, FLEET_MARKERS, POWER_COLORS, SUPPLY_CENTER_MARKERS } from "../replayMapData";
import type { AdjustmentMarks, MapOrder, UnitRef } from "./replayMapOrders";

export type BoardPayload = {
  phase: string;
  units: { power: string; type: string; location: string }[];
  supplyCenters: Record<string, string[]>;
};

/**
 * Runtime guard for untrusted `BOARD_STATE` frame payloads (which arrive as `unknown` over the
 * wire) so a malformed or legacy frame is dropped instead of throwing deep in the map renderer.
 */
export function isBoardPayload(value: unknown): value is BoardPayload {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Record<string, unknown>;
  if (typeof candidate.phase !== "string") return false;
  if (!Array.isArray(candidate.units)) return false;
  for (const unit of candidate.units) {
    if (typeof unit !== "object" || unit === null) return false;
    const u = unit as Record<string, unknown>;
    if (typeof u.power !== "string" || typeof u.type !== "string" || typeof u.location !== "string") {
      return false;
    }
  }
  if (
    typeof candidate.supplyCenters !== "object" ||
    candidate.supplyCenters === null ||
    Array.isArray(candidate.supplyCenters)
  ) {
    return false;
  }
  for (const territories of Object.values(candidate.supplyCenters)) {
    if (!Array.isArray(territories) || territories.some((territory) => typeof territory !== "string")) {
      return false;
    }
  }
  return true;
}

interface MapPoint {
  x: number;
  y: number;
}

interface ScFillTarget {
  node: Element;
  originalFill: string;
}

export interface PreparedReplayMapTemplate {
  svg: SVGSVGElement;
  unitPositions: Record<string, MapPoint>;
  /**
   * Original fills of each supply-center marker's fill-bearing nodes, captured once so tints can be
   * reset and reapplied in place between renders (no reliance on a fixed descendant order).
   */
  scFills: Record<string, ScFillTarget[]>;
}

export interface RenderedReplayMap {
  svgMarkup: string;
  missing: string[];
}

const MAP_VIEWBOX = "0 0 1152 966";
const UNIT_MARKER_ID = /^[AF]_[A-Z]+(?::[A-Z]+)?$/;
const SVG_NS = "http://www.w3.org/2000/svg";

export function prepareReplayMapTemplate(svgTemplate: string): PreparedReplayMapTemplate {
  const document = new DOMParser().parseFromString(svgTemplate, "image/svg+xml");
  sanitizeSvg(document);
  const unitPositions: Record<string, MapPoint> = {};
  for (const node of document.querySelectorAll("[id]")) {
    const id = node.getAttribute("id");
    if (!id || !UNIT_MARKER_ID.test(id)) continue;

    const circle = node.querySelector("circle");
    const cx = circle?.getAttribute("cx");
    const cy = circle?.getAttribute("cy");
    if (!cx || !cy) continue;

    unitPositions[id] = { x: Number(cx), y: Number(cy) };
    node.setAttribute("display", "none");
  }

  // Capture the fillable nodes of every supply-center marker once, so tinting can be applied and
  // later reset in place instead of relying on a fixed order of fill-bearing descendants.
  const scFills: Record<string, ScFillTarget[]> = {};
  for (const [markerId, marker] of markerIdMap(document, /_SC$/)) {
    const fills = Array.from(marker.querySelectorAll("[fill]")).filter(
      (node) => node.getAttribute("fill") !== "none",
    );
    scFills[markerId] = fills.slice(0, 2).map((node) => ({
      node,
      originalFill: node.getAttribute("fill") ?? "",
    }));
  }

  const svg = document.documentElement;
  svg.setAttribute("viewBox", svg.getAttribute("viewBox") ?? MAP_VIEWBOX);
  svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
  // Capped to the viewport (less the page chrome); preserveAspectRatio letterboxes the board.
  svg.setAttribute("style", "width: 100%; height: auto; max-height: calc(100dvh - 14rem); display: block;");

  return { svg: svg as unknown as SVGSVGElement, unitPositions, scFills };
}

export function renderReplayMapSvg(
  board: BoardPayload,
  template: PreparedReplayMapTemplate,
  orders: MapOrder[] = [],
  dislodged: UnitRef[] = [],
  adjustments: AdjustmentMarks = { built: [], disbanded: [] },
): RenderedReplayMap {
  // Render in place on the shared template so the map is only ever parsed once. Supply-center
  // tints from the previous render are reset first so a power that no longer holds a center stops
  // being tinted.
  resetSupplyCenterTints(template);

  for (const [power, territories] of Object.entries(board.supplyCenters).sort(([left], [right]) =>
    left.localeCompare(right),
  )) {
    const palette = POWER_COLORS[power];
    if (!palette) continue;

    for (const territory of [...territories].sort()) {
      const markerId = SUPPLY_CENTER_MARKERS[territory];
      if (markerId) tintSupplyCenter(template.scFills[markerId], palette.background);
    }
  }

  template.svg.querySelector("#REPLAY_UNITS")?.remove();
  template.svg.querySelector("#REPLAY_ORDERS")?.remove();

  const doc = template.svg.ownerDocument ?? document;
  const createElement = (name: string) => doc.createElementNS(SVG_NS, name);

  const overlay = createElement("g");
  overlay.setAttribute("id", "REPLAY_UNITS");

  const missing: string[] = [];
  const dislodgedUnits = new Set(dislodged.map((unit) => unitKey(unit.power, unit.location)));
  const stripePatterns = new Set<string>();
  const holdingUnits = new Set(
    orders.filter((order) => order.type === "HOLD").map((order) => unitKey(order.power, order.location)),
  );
  const isDislodged = (unit: { power: string; location: string }) =>
    dislodgedUnits.has(unitKey(unit.power, unit.location));
  const builtUnits = new Set(adjustments.built.map((unit) => unitKey(unit.power, unit.location)));
  const disbandedUnits = new Set(adjustments.disbanded.map((unit) => unitKey(unit.power, unit.location)));
  const isBuilt = (unit: { power: string; location: string }) => builtUnits.has(unitKey(unit.power, unit.location));
  const markerOf = (unit: { type: string; location: string }) =>
    unit.type === "ARMY" ? ARMY_MARKERS[unit.location] : FLEET_MARKERS[unit.location];
  const markerUse = new Map<string, number>();
  for (const unit of board.units) {
    const markerId = markerOf(unit);
    if (markerId) markerUse.set(markerId, (markerUse.get(markerId) ?? 0) + 1);
  }
  // A unit dislodged this turn is drawn first, so the unit that took its place covers it.
  const stacked = new Set(
    board.units.flatMap((unit) => {
      const markerId = markerOf(unit);
      return markerId && isDislodged(unit) && (markerUse.get(markerId) ?? 0) > 1
        ? [unitKey(unit.power, unit.location)]
        : [];
    }),
  );
  const drawOrder = [...board.units].sort(compareUnits);
  drawOrder.sort((left, right) => Number(isDislodged(right)) - Number(isDislodged(left)));
  // New units are drawn last so their burst is not covered by a neighbour.
  drawOrder.sort((left, right) => Number(isBuilt(left)) - Number(isBuilt(right)));
  for (const unit of drawOrder) {
    const markerId = markerOf(unit);
    const point = markerId ? template.unitPositions[markerId] : undefined;
    if (!markerId || !point) {
      missing.push(`${unit.type} ${unit.location}`);
      continue;
    }

    const palette = POWER_COLORS[unit.power] ?? { background: "#4b5563", color: "#ffffff" };
    const group = createElement("g");
    // Nudge a dislodged unit off the unit sharing its marker so both discs stay visible.
    const shift = stacked.has(unitKey(unit.power, unit.location)) ? -STACK_OFFSET : 0;
    const built = isBuilt(unit);
    group.setAttribute("transform", `translate(${point.x + shift} ${point.y + shift})`);

    const title = createElement("title");
    title.textContent = `${unit.power} ${unit.type === "ARMY" ? "A" : "F"} at ${unit.location}`;
    group.appendChild(title);

    // A dislodged unit loses its solid fill (it is striped); a disbanded one is 75% transparent.
    const hollow = isDislodged(unit);
    if (disbandedUnits.has(unitKey(unit.power, unit.location))) group.setAttribute("opacity", "0.25");

    if (built) group.appendChild(shape(createElement, "circle", { r: 20, fill: "#fde047", "fill-opacity": 0.65 }));

    const circle = createElement("circle");
    circle.setAttribute("r", "13");
    circle.setAttribute("fill", hollow ? "none" : palette.background);
    circle.setAttribute("stroke", outlineColor(palette.background));
    // A unit ordered to hold gets a thicker, dashed outline instead of a separate ring.
    const holding = holdingUnits.has(unitKey(unit.power, unit.location));
    circle.setAttribute("stroke-width", holding ? "3" : "1.5");
    if (holding) circle.setAttribute("stroke-dasharray", "5 3");
    group.appendChild(circle);

    // A dislodged unit is striped with its own colour, drawn under the letter.
    if (isDislodged(unit)) {
      const patternId = `REPLAY_STRIPES_${unit.power}`;
      if (!stripePatterns.has(patternId)) {
        stripePatterns.add(patternId);
        overlay.appendChild(stripePattern(createElement, patternId, palette.background));
      }
      group.appendChild(shape(createElement, "circle", { r: 13, fill: `url(#${patternId})` }));
    }

    const text = createElement("text");
    text.setAttribute("y", "1");
    text.setAttribute("fill", hollow ? outlineColor(palette.background) : palette.color);
    text.setAttribute("font-family", "system-ui, sans-serif");
    text.setAttribute("font-size", "11");
    text.setAttribute("font-weight", "700");
    text.setAttribute("text-anchor", "middle");
    text.setAttribute("dominant-baseline", "middle");
    text.textContent = unit.type === "ARMY" ? "A" : "F";
    group.appendChild(text);

    overlay.appendChild(group);
  }

  // Order arrows go under the unit discs so each disc stays readable at the arrow's tail.
  if (orders.length > 0) template.svg.appendChild(buildOrdersOverlay(board, template, orders, createElement, stacked));
  template.svg.appendChild(overlay);
  template.svg.setAttribute("role", "img");
  template.svg.setAttribute("aria-label", `Diplomacy board for ${board.phase}`);

  return { svgMarkup: new XMLSerializer().serializeToString(template.svg), missing };
}

const UNIT_RADIUS = 13;

const STACK_OFFSET = 8;
const ARROW_HEAD_LENGTH = 12;
const ARROW_HEAD_HALF_WIDTH = 5;
const MARKER_HEAD_HALF_SIZE = 5;
const LIGHT_OUTLINE_MIX = new Map(
  (
    [
      ["ENGLAND", 0.2],
      ["GERMANY", 0.4],
    ] as const
  ).flatMap(([power, ratio]) => {
    const background = POWER_COLORS[power]?.background;
    return background ? [[background, ratio] as const] : [];
  }),
);
// Butt caps keep the dash gaps open.
const DASHED_ORDER_LINE = { "stroke-width": 3.5, "stroke-dasharray": "6 4", "stroke-linecap": "butt" };

function stripCoast(name: string): string {
  return name.replace(/ (North |South |East )?Coast$/, "");
}

function stripePattern(createElement: (name: string) => Element, id: string, color: string): Element {
  const pattern = shape(createElement, "pattern", {
    id,
    patternUnits: "userSpaceOnUse",
    width: 5,
    height: 5,
    patternTransform: "rotate(45)",
  });
  pattern.appendChild(shape(createElement, "rect", { width: 2.5, height: 5, fill: color }));
  return pattern;
}

function unitKey(power: string, location: string): string {
  return `${power}|${stripCoast(location)}`;
}

function buildOrdersOverlay(
  board: BoardPayload,
  template: Pick<PreparedReplayMapTemplate, "unitPositions">,
  orders: MapOrder[],
  createElement: (name: string) => Element,
  stackedUnits: ReadonlySet<string> = new Set(),
): Element {
  const unitTypes = new Map(
    board.units.map((unit) => [`${unit.power}|${stripCoast(unit.location)}`, unit.type] as const),
  );
  const pointFor = (name: string, unitType: string | undefined): MapPoint | undefined => {
    const army = [ARMY_MARKERS[name], ARMY_MARKERS[stripCoast(name)]];
    const fleet = [FLEET_MARKERS[name], FLEET_MARKERS[`${name} Coast`]];
    const markerIds = unitType === "FLEET" ? [...fleet, ...army] : [...army, ...fleet];
    for (const markerId of markerIds) {
      const point = markerId ? template.unitPositions[markerId] : undefined;
      if (point) return point;
    }
    return undefined;
  };

  const group = createElement("g");
  group.setAttribute("id", "REPLAY_ORDERS");
  group.setAttribute("fill", "none");
  group.setAttribute("stroke-linecap", "round");

  for (const order of orders) {
    const unitType = order.unitType ?? unitTypes.get(`${order.power}|${stripCoast(order.location)}`);
    const base = pointFor(order.location, unitType);
    if (!base) continue;
    // An order from a dislodged unit starts at its offset disc, not at the victor's.
    const from = stackedUnits.has(unitKey(order.power, order.location))
      ? { x: base.x - STACK_OFFSET, y: base.y - STACK_OFFSET }
      : base;

    const color = POWER_COLORS[order.power];
    const stroke = color?.background ?? "#4b5563";
    const node = createElement("g");
    node.setAttribute("stroke", stroke);
    node.setAttribute("data-order-type", order.type);

    const title = createElement("title");
    const target = order.destination ?? order.source;
    title.textContent = `${order.power} ${order.type} ${order.location}${target ? ` → ${target}` : ""}`;
    node.appendChild(title);

    if (order.type === "HOLD") {
      continue;
    } else if (order.type === "CONVOY_TRANSPORT") {
      // The convoy runs from the convoyed army, through this fleet, to the army's destination.
      const origin = order.source ? pointFor(order.source, "ARMY") : undefined;
      const to = order.destination ? pointFor(order.destination, "ARMY") : undefined;
      if (!origin || !to) continue;
      node.appendChild(line(createElement, origin, from, DASHED_ORDER_LINE));
      appendArrow(createElement, node, from, to, stroke, DASHED_ORDER_LINE, "circle");
    } else if (order.type === "SUPPORT") {
      const supportedMoves = order.destination && order.destination !== order.source;
      // A supported move points at the move's destination, a supported hold at the held unit.
      const to = pointFor((supportedMoves ? order.destination : order.source) ?? "", undefined);
      if (!to) continue;
      // A square head marks defensive (hold) support.
      appendArrow(createElement, node, from, to, stroke, DASHED_ORDER_LINE, supportedMoves ? "arrow" : "square");
    } else {
      const to = order.destination ? pointFor(order.destination, unitType) : undefined;
      if (!to) continue;
      appendArrow(createElement, node, from, to, stroke, { "stroke-width": 3.5 });
    }
    group.appendChild(outlineOf(node, outlineColor(stroke)));
    group.appendChild(node);
  }
  return group;
}

export type LegendSampleKind = "move" | "supportMove" | "supportHold" | "convoy" | "hold" | "dislodged";

const LEGEND_WIDTH = 120;
const LEGEND_HEIGHT = 30;
const LEGEND_COLOR = "#4b5563";
const LEGEND_BOARD: BoardPayload = { phase: "", units: [], supplyCenters: {} };
// The target unit's centre sits past the right edge: heads stop a disc radius short of it.
const LEGEND_TAIL = { x: 4, y: 15 };
const LEGEND_TARGET = { x: LEGEND_WIDTH - 6 + UNIT_RADIUS + 2, y: 15 };
const LEGEND_ORDER_SAMPLES: Record<
  "move" | "supportMove" | "supportHold" | "convoy",
  { orders: MapOrder[]; positions: Record<string, MapPoint> }
> = {
  move: {
    orders: [{ type: "MOVE", location: "Paris", destination: "Burgundy", power: "" }],
    positions: { A_PAR: LEGEND_TAIL, A_BUR: LEGEND_TARGET },
  },
  supportMove: {
    orders: [{ type: "SUPPORT", location: "Marseilles", source: "Paris", destination: "Burgundy", power: "" }],
    positions: { A_MAR: LEGEND_TAIL, A_BUR: LEGEND_TARGET },
  },
  supportHold: {
    orders: [{ type: "SUPPORT", location: "Marseilles", source: "Paris", power: "" }],
    positions: { A_MAR: LEGEND_TAIL, A_PAR: LEGEND_TARGET },
  },
  convoy: {
    orders: [{ type: "CONVOY_TRANSPORT", location: "North Sea", source: "Liverpool", destination: "Norway", power: "" }],
    positions: { A_LVP: LEGEND_TAIL, F_NTH: { x: LEGEND_WIDTH / 2, y: 15 }, A_NWY: LEGEND_TARGET },
  },
};

/** A small standalone SVG showing one order or unit marking, drawn with the map's own styles. */
export function renderLegendSampleSvg(kind: LegendSampleKind): string {
  const createElement = (name: string) => document.createElementNS(SVG_NS, name);
  const svg = shape(createElement, "svg", {
    xmlns: SVG_NS,
    viewBox: `0 0 ${LEGEND_WIDTH} ${LEGEND_HEIGHT}`,
    width: LEGEND_WIDTH,
    height: LEGEND_HEIGHT,
    "aria-hidden": "true",
  });

  if (kind === "hold" || kind === "dislodged") {
    const outline = outlineColor(LEGEND_COLOR);
    const group = shape(createElement, "g", { transform: `translate(${LEGEND_WIDTH / 2} ${LEGEND_HEIGHT / 2})` });
    const disc = shape(createElement, "circle", {
      r: UNIT_RADIUS,
      fill: kind === "dislodged" ? "none" : LEGEND_COLOR,
      stroke: outline,
      "stroke-width": kind === "hold" ? 3 : 1.5,
    });
    if (kind === "hold") disc.setAttribute("stroke-dasharray", "5 3");
    group.appendChild(disc);
    if (kind === "dislodged") {
      svg.appendChild(stripePattern(createElement, "LEGEND_STRIPES", LEGEND_COLOR));
      group.appendChild(shape(createElement, "circle", { r: UNIT_RADIUS, fill: "url(#LEGEND_STRIPES)" }));
    }
    const text = shape(createElement, "text", {
      y: 1,
      fill: kind === "dislodged" ? outline : "#ffffff",
      "font-family": "system-ui, sans-serif",
      "font-size": 11,
      "font-weight": 700,
      "text-anchor": "middle",
      "dominant-baseline": "middle",
    });
    text.textContent = "A";
    group.appendChild(text);
    svg.appendChild(group);
  } else {
    const sample = LEGEND_ORDER_SAMPLES[kind];
    svg.appendChild(buildOrdersOverlay(LEGEND_BOARD, { unitPositions: sample.positions }, sample.orders, createElement));
  }
  return new XMLSerializer().serializeToString(svg);
}

// Pieces, rings and arrows share one scheme: the team colour, outlined in a darker shade of it.
export function outlineColor(background: string): string {
  // Dark powers get a lighter outline, since a darker one would vanish into the fill.
  const lightMix = LIGHT_OUTLINE_MIX.get(background);
  if (lightMix !== undefined) return mixColor(background, "#ffffff", lightMix);
  return mixColor(background, "#000000", 0.3);
}

function outlineOf(node: Element, color: string): Element {
  const outline = node.cloneNode(true) as Element;
  outline.removeAttribute("data-order-type");
  outline.setAttribute("stroke", color);
  outline.querySelectorAll("title").forEach((title) => title.remove());
  outline.querySelectorAll("line, circle, polygon").forEach((child) => {
    const width = Number(child.getAttribute("stroke-width") ?? 1);
    child.setAttribute("stroke-width", String(width + 3));
    if (child.hasAttribute("fill")) child.setAttribute("fill", color);
  });
  return outline;
}

function shape(
  createElement: (name: string) => Element,
  name: string,
  attributes: Record<string, string | number>,
): Element {
  const element = createElement(name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, String(value));
  return element;
}

function line(
  createElement: (name: string) => Element,
  from: MapPoint,
  to: MapPoint,
  attributes: Record<string, string | number>,
): Element {
  return shape(createElement, "line", { x1: from.x, y1: from.y, x2: to.x, y2: to.y, ...attributes });
}

// The shaft stops at the head's base, and the head's tip stops at the destination disc's edge.
function appendArrow(
  createElement: (name: string) => Element,
  parent: Element,
  from: MapPoint,
  to: MapPoint,
  color: string,
  attributes: Record<string, string | number>,
  head: "arrow" | "square" | "circle" = "arrow",
) {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy);
  if (length < 1) return;
  const ux = dx / length;
  const uy = dy / length;
  const tip = { x: to.x - ux * (UNIT_RADIUS + 2), y: to.y - uy * (UNIT_RADIUS + 2) };
  if (head !== "arrow") {
    const half = MARKER_HEAD_HALF_SIZE;
    const center = { x: tip.x - ux * half, y: tip.y - uy * half };
    parent.appendChild(line(createElement, from, center, attributes));
    if (head === "circle") {
      parent.appendChild(
        shape(createElement, "circle", { cx: center.x, cy: center.y, r: half, fill: color, "stroke-width": 1 }),
      );
      return;
    }
    const corners = [
      { x: center.x + ux * half - uy * half, y: center.y + uy * half + ux * half },
      { x: center.x + ux * half + uy * half, y: center.y + uy * half - ux * half },
      { x: center.x - ux * half + uy * half, y: center.y - uy * half - ux * half },
      { x: center.x - ux * half - uy * half, y: center.y - uy * half + ux * half },
    ];
    parent.appendChild(
      shape(createElement, "polygon", {
        points: corners.map((point) => `${point.x.toFixed(1)},${point.y.toFixed(1)}`).join(" "),
        fill: color,
        "stroke-width": 1,
      }),
    );
    return;
  }
  const base = { x: tip.x - ux * ARROW_HEAD_LENGTH, y: tip.y - uy * ARROW_HEAD_LENGTH };
  parent.appendChild(line(createElement, from, base, attributes));
  const points = [
    tip,
    { x: base.x - uy * ARROW_HEAD_HALF_WIDTH, y: base.y + ux * ARROW_HEAD_HALF_WIDTH },
    { x: base.x + uy * ARROW_HEAD_HALF_WIDTH, y: base.y - ux * ARROW_HEAD_HALF_WIDTH },
  ];
  parent.appendChild(
    shape(createElement, "polygon", {
      points: points.map((point) => `${point.x.toFixed(1)},${point.y.toFixed(1)}`).join(" "),
      fill: color,
      "stroke-width": 1,
    }),
  );
}

function compareUnits(
  left: { power: string; type: string; location: string },
  right: { power: string; type: string; location: string },
): number {
  return (
    left.power.localeCompare(right.power) ||
    left.type.localeCompare(right.type) ||
    left.location.localeCompare(right.location)
  );
}

function sanitizeSvg(document: XMLDocument) {
  document.querySelectorAll("script, style, foreignObject").forEach((node) => node.remove());
  document.querySelectorAll("*").forEach((node) => {
    for (const attribute of [...node.attributes]) {
      const name = attribute.name.toLowerCase();
      if (name.startsWith("on")) node.removeAttribute(attribute.name);
      if ((name === "href" || name.endsWith(":href")) && !isSafeSvgHref(attribute.value)) {
        node.removeAttribute(attribute.name);
      }
      if (name === "style" && isUnsafeInlineStyle(attribute.value)) {
        node.removeAttribute(attribute.name);
      }
    }
  });
}

function markerIdMap(scope: Document, suffix: RegExp): [string, Element][] {
  const entries: [string, Element][] = [];
  for (const node of scope.querySelectorAll("[id]")) {
    const id = node.getAttribute("id");
    if (id && suffix.test(id)) entries.push([id, node]);
  }
  return entries;
}

function isSafeSvgHref(value: string): boolean {
  const normalized = value.trim().toLowerCase();
  return normalized.startsWith("#") || normalized.startsWith("data:image/");
}

function isUnsafeInlineStyle(value: string): boolean {
  return /url\s*\(|@import|expression\s*\(/i.test(value);
}

function tintSupplyCenter(fills: ScFillTarget[] | undefined, color: string) {
  if (!fills?.length) return;
  fills[0].node.setAttribute("fill", color);
  if (fills[1]) fills[1].node.setAttribute("fill", mixColor(color, "#ffffff", 0.45));
}

function resetSupplyCenterTints(template: PreparedReplayMapTemplate) {
  for (const targets of Object.values(template.scFills)) {
    for (const target of targets) {
      target.node.setAttribute("fill", target.originalFill);
    }
  }
}

function mixColor(left: string, right: string, ratio: number): string {
  const a = hexToRgb(left);
  const b = hexToRgb(right);
  if (!a || !b) return left;
  const mix = (start: number, end: number) => Math.round(start * (1 - ratio) + end * ratio);
  return `#${[mix(a.r, b.r), mix(a.g, b.g), mix(a.b, b.b)]
    .map((value) => value.toString(16).padStart(2, "0"))
    .join("")}`;
}

function hexToRgb(color: string): { r: number; g: number; b: number } | null {
  const match = /^#?([0-9a-f]{6})$/i.exec(color.trim());
  if (!match) return null;
  const value = match[1];
  return {
    r: Number.parseInt(value.slice(0, 2), 16),
    g: Number.parseInt(value.slice(2, 4), 16),
    b: Number.parseInt(value.slice(4, 6), 16),
  };
}
