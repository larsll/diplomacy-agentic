import { ARMY_MARKERS, FLEET_MARKERS, POWER_COLORS, SUPPLY_CENTER_MARKERS } from "../replayMapData";

export type BoardPayload = {
  phase: string;
  units: { power: string; type: string; location: string }[];
  supplyCenters: Record<string, string[]>;
};

interface MapPoint {
  x: number;
  y: number;
}

export interface PreparedReplayMapTemplate {
  svg: SVGSVGElement;
  unitPositions: Record<string, MapPoint>;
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

  const svg = document.documentElement;
  svg.setAttribute("viewBox", svg.getAttribute("viewBox") ?? MAP_VIEWBOX);
  svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
  svg.setAttribute("style", "width: 100%; height: auto; display: block;");

  return { svg: svg as unknown as SVGSVGElement, unitPositions };
}

export function renderReplayMapSvg(
  board: BoardPayload,
  template: PreparedReplayMapTemplate,
): RenderedReplayMap {
  const svg = template.svg.cloneNode(true) as SVGSVGElement;
  for (const [power, territories] of Object.entries(board.supplyCenters).sort(([left], [right]) =>
    left.localeCompare(right),
  )) {
    const palette = POWER_COLORS[power];
    if (!palette) continue;

    for (const territory of [...territories].sort()) {
      const markerId = SUPPLY_CENTER_MARKERS[territory];
      if (markerId) tintSupplyCenter(findMarker(svg, markerId), palette.background);
    }
  }

  const overlay = svg.ownerDocument.createElementNS(SVG_NS, "g");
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
    const group = svg.ownerDocument.createElementNS(SVG_NS, "g");
    group.setAttribute("transform", `translate(${point.x} ${point.y})`);

    const title = svg.ownerDocument.createElementNS(SVG_NS, "title");
    title.textContent = `${unit.power} ${unit.type === "ARMY" ? "A" : "F"} at ${unit.location}`;
    group.appendChild(title);

    const circle = svg.ownerDocument.createElementNS(SVG_NS, "circle");
    circle.setAttribute("r", "13");
    circle.setAttribute("fill", palette.background);
    circle.setAttribute("stroke", palette.borderColor ?? "#1f2933");
    circle.setAttribute("stroke-width", "1.5");
    group.appendChild(circle);

    const text = svg.ownerDocument.createElementNS(SVG_NS, "text");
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

  svg.appendChild(overlay);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `Diplomacy board for ${board.phase}`);

  return { svgMarkup: new XMLSerializer().serializeToString(svg), missing };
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

function findMarker(svg: SVGSVGElement, markerId: string): Element | null {
  return svg.querySelector(`[id="${markerId}"]`);
}

function isSafeSvgHref(value: string): boolean {
  const normalized = value.trim().toLowerCase();
  return normalized.startsWith("#") || normalized.startsWith("data:image/");
}

function isUnsafeInlineStyle(value: string): boolean {
  return /url\s*\(|@import|expression\s*\(/i.test(value);
}

function tintSupplyCenter(marker: Element | null, color: string) {
  if (!marker) return;

  const fills = Array.from(marker.querySelectorAll("[fill]")).filter((node) => node.getAttribute("fill") !== "none");
  fills[0]?.setAttribute("fill", color);
  fills[1]?.setAttribute("fill", mixColor(color, "#ffffff", 0.45));
}

function mixColor(left: string, right: string, ratio: number): string {
  const a = hexToRgb(left);
  const b = hexToRgb(right);
  const mix = (start: number, end: number) => Math.round(start * (1 - ratio) + end * ratio);
  return `#${[mix(a.r, b.r), mix(a.g, b.g), mix(a.b, b.b)]
    .map((value) => value.toString(16).padStart(2, "0"))
    .join("")}`;
}

function hexToRgb(color: string): { r: number; g: number; b: number } {
  const normalized = color.replace("#", "");
  return {
    r: Number.parseInt(normalized.slice(0, 2), 16),
    g: Number.parseInt(normalized.slice(2, 4), 16),
    b: Number.parseInt(normalized.slice(4, 6), 16),
  };
}
