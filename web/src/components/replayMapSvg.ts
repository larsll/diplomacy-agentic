import { ARMY_MARKERS, FLEET_MARKERS, POWER_COLORS, SUPPLY_CENTER_MARKERS } from "../replayMapData";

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
  svg.setAttribute("style", "width: 100%; height: auto; display: block;");

  return { svg: svg as unknown as SVGSVGElement, unitPositions, scFills };
}

export function renderReplayMapSvg(
  board: BoardPayload,
  template: PreparedReplayMapTemplate,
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

  const doc = template.svg.ownerDocument ?? document;
  const createElement = (name: string) => doc.createElementNS(SVG_NS, name);

  const overlay = createElement("g");
  overlay.setAttribute("id", "REPLAY_UNITS");

  const missing: string[] = [];
  for (const unit of [...board.units].sort(compareUnits)) {
    const markerId = unit.type === "ARMY" ? ARMY_MARKERS[unit.location] : FLEET_MARKERS[unit.location];
    const point = markerId ? template.unitPositions[markerId] : undefined;
    if (!markerId || !point) {
      missing.push(`${unit.type} ${unit.location}`);
      continue;
    }

    const palette = POWER_COLORS[unit.power] ?? { background: "#4b5563", color: "#ffffff" };
    const group = createElement("g");
    group.setAttribute("transform", `translate(${point.x} ${point.y})`);

    const title = createElement("title");
    title.textContent = `${unit.power} ${unit.type === "ARMY" ? "A" : "F"} at ${unit.location}`;
    group.appendChild(title);

    const circle = createElement("circle");
    circle.setAttribute("r", "13");
    circle.setAttribute("fill", palette.background);
    circle.setAttribute("stroke", palette.borderColor ?? "#1f2933");
    circle.setAttribute("stroke-width", "1.5");
    group.appendChild(circle);

    const text = createElement("text");
    text.setAttribute("y", "1");
    text.setAttribute("fill", palette.color);
    text.setAttribute("font-family", "system-ui, sans-serif");
    text.setAttribute("font-size", "11");
    text.setAttribute("font-weight", "700");
    text.setAttribute("text-anchor", "middle");
    text.setAttribute("dominant-baseline", "middle");
    text.textContent = unit.type === "ARMY" ? "A" : "F";
    group.appendChild(text);

    overlay.appendChild(group);
  }

  template.svg.appendChild(overlay);
  template.svg.setAttribute("role", "img");
  template.svg.setAttribute("aria-label", `Diplomacy board for ${board.phase}`);

  return { svgMarkup: new XMLSerializer().serializeToString(template.svg), missing };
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
