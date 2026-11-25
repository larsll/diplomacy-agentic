import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import { useEffect, useMemo, useState } from "react";

import diplomacyMapAssetUrl from "../assets/diplomacy.svg";
import MapLegendModal from "./mapLegendModal";
import type { AdjustmentMarks, MapOrder, UnitRef } from "./replayMapOrders";
import { prepareReplayMapTemplate, renderReplayMapSvg, type BoardPayload } from "./replayMapSvg";

let diplomacyMapSvgPromise: Promise<string> | null = null;
let diplomacyMapSvgCache: string | null = null;

export default function ReplayMap({
  board,
  orders,
  dislodged,
  adjustments,
}: {
  board: BoardPayload | undefined;
  orders?: MapOrder[];
  dislodged?: UnitRef[];
  adjustments?: AdjustmentMarks;
}) {
  const [svgTemplate, setSvgTemplate] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [showLegend, setShowLegend] = useState(false);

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

  const template = useMemo(() => (svgTemplate ? prepareReplayMapTemplate(svgTemplate) : null), [svgTemplate]);
  const renderedMap = useMemo(
    () => (board && template ? renderReplayMapSvg(board, template, orders, dislodged, adjustments) : null),
    [board, template, orders, dislodged, adjustments],
  );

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
      <div
        aria-hidden="true"
        style={{ width: "100%", minWidth: 0 }}
        dangerouslySetInnerHTML={{ __html: renderedMap.svgMarkup }}
      />
      {renderedMap.missing.length > 0 ? (
        <Box color="text-body-secondary" fontSize="body-s">
          Unplaced on map: {renderedMap.missing.join(", ")}
        </Box>
      ) : null}
      <Box float="right">
        <Button variant="inline-link" onClick={() => setShowLegend(true)}>
          Map legend
        </Button>
      </Box>
      <MapLegendModal visible={showLegend} onClose={() => setShowLegend(false)} />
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
