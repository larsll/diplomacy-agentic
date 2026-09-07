import Box from "@cloudscape-design/components/box";
import Header from "@cloudscape-design/components/header";
import { useEffect, useMemo, useState } from "react";

import diplomacyMapAssetUrl from "../assets/diplomacy.svg";
import { ARMY_MARKERS, FLEET_MARKERS, POWER_COLORS, SUPPLY_CENTER_MARKERS } from "../replayMapData";

type BoardPayload = {
  phase: string;
  units: { power: string; type: string; location: string }[];
  supplyCenters: Record<string, string[]>;
};

interface MapPoint {
  x: number;
  y: number;
}

interface UnitMarker {
  key: string;
  x: number;
  y: number;
  power: string;
  label: string;
  location: string;
}

const MAP_VIEWBOX = "0 0 1152 966";
const UNIT_MARKER_ID = /^[AF]_[A-Z]+(?::[A-Z]+)?$/;
let diplomacyMapSvgPromise: Promise<string> | null = null;
let diplomacyMapSvgCache: string | null = null;

interface PreparedTemplate {
  svg: SVGSVGElement;
  unitPositions: Record<string, MapPoint>;
}

export default function ReplayMap({ board }: { board: BoardPayload | undefined }) {
  const [svgTemplate, setSvgTemplate] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    loadDiplomacyMapSvg()
      .then((svg) => {
        if (cancelled) return;
        setSvgTemplate(svg);
        setLoadError(null);
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setLoadError(error instanceof Error ? error.message : "Unable to load diplomacy map.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const template = useMemo<PreparedTemplate | null>(() => {
    if (!svgTemplate) return null;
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
  }, [svgTemplate]);

  const renderedMap = useMemo(() => {
    if (!board || !template) return null;

    const svg = template.svg.cloneNode(true) as SVGSVGElement;
    for (const [power, territories] of Object.entries(board.supplyCenters)) {
      const palette = POWER_COLORS[power];
      if (!palette) continue;

      for (const territory of territories) {
        const markerId = SUPPLY_CENTER_MARKERS[territory];
        if (markerId) tintSupplyCenter(findMarker(svg, markerId), palette.background);
      }
    }

    const units: UnitMarker[] = [];
    const missing: string[] = [];
    for (const unit of board.units) {
      const markerId = unit.type === "ARMY" ? ARMY_MARKERS[unit.location] : FLEET_MARKERS[unit.location];
      const point = markerId ? template.unitPositions[markerId] : undefined;
      if (!markerId || !point) {
        missing.push(`${unit.type} ${unit.location}`);
        continue;
      }

      units.push({
        key: `${unit.power}:${unit.type}:${unit.location}`,
        x: point.x,
        y: point.y,
        power: unit.power,
        label: unit.type === "ARMY" ? "A" : "F",
        location: unit.location,
      });
    }

    return { svgMarkup: svg.outerHTML, units, missing };
  }, [board, template]);

  if (!board) return null;
  if (loadError) {
    return (
      <div role="alert" aria-live="assertive">
        <Box color="text-status-error">{loadError}</Box>
      </div>
    );
  }
  if (!renderedMap) {
    return (
      <div role="status" aria-live="polite">
        <Box color="text-body-secondary">Loading map…</Box>
      </div>
    );
  }

  return (
    <Box>
      <Header variant="h3">Map — {board.phase}</Header>
      <div style={{ position: "relative", width: "100%" }}>
        <div dangerouslySetInnerHTML={{ __html: renderedMap.svgMarkup }} />
        <svg
          aria-label={`Diplomacy board for ${board.phase}`}
          viewBox={MAP_VIEWBOX}
          style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}
        >
          {renderedMap.units.map((unit) => {
            const palette = POWER_COLORS[unit.power] ?? { background: "#4b5563", color: "#ffffff" };
            return (
              <g key={unit.key} transform={`translate(${unit.x} ${unit.y})`}>
                <title>
                  {unit.power} {unit.label} at {unit.location}
                </title>
                <circle
                  r="13"
                  fill={palette.background}
                  stroke={palette.borderColor ?? "#1f2933"}
                  strokeWidth="1.5"
                />
                <text
                  y="1"
                  fill={palette.color}
                  fontFamily="system-ui, sans-serif"
                  fontSize="11"
                  fontWeight="700"
                  textAnchor="middle"
                  dominantBaseline="middle"
                >
                  {unit.label}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
      {renderedMap.missing.length > 0 ? (
        <Box color="text-body-secondary" fontSize="body-s">
          Unplaced on map: {renderedMap.missing.join(", ")}
        </Box>
      ) : null}
    </Box>
  );
}

function loadDiplomacyMapSvg(): Promise<string> {
  if (diplomacyMapSvgCache) return Promise.resolve(diplomacyMapSvgCache);
  diplomacyMapSvgPromise ??= fetch(diplomacyMapAssetUrl).then(async (response) => {
    if (!response.ok) throw new Error(`Unable to load diplomacy map: ${response.status}`);
    const svg = await response.text();
    diplomacyMapSvgCache = svg;
    return svg;
  });
  return diplomacyMapSvgPromise.catch((error: unknown) => {
    diplomacyMapSvgPromise = null;
    throw error;
  });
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
