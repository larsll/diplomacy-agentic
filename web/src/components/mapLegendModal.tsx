import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Header from "@cloudscape-design/components/header";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useMemo } from "react";

import { renderLegendSampleSvg, type LegendSampleKind } from "./replayMapSvg";

const ENTRIES: { kind: LegendSampleKind; title: string; description: string }[] = [
  { kind: "move", title: "Move", description: "Solid line with an arrowhead at the destination." },
  {
    kind: "supportMove",
    title: "Support a move",
    description: "Dashed line with an arrowhead at the destination of the supported move.",
  },
  {
    kind: "supportHold",
    title: "Support a hold (defensive)",
    description: "Dashed line with a square at the unit being defended.",
  },
  {
    kind: "convoy",
    title: "Convoy",
    description: "Dashed line from the convoyed army, through the fleet, to a circle at the destination.",
  },
  { kind: "hold", title: "Hold", description: "Dashed outline around the unit." },
  { kind: "dislodged", title: "Dislodged", description: "Striped unit, shown once the turn is adjudicated." },
];

interface MapLegendModalProps {
  visible: boolean;
  onClose: () => void;
}

export default function MapLegendModal({ visible, onClose }: MapLegendModalProps) {
  const samples = useMemo(
    () => (visible ? ENTRIES.map((entry) => ({ ...entry, svg: renderLegendSampleSvg(entry.kind) })) : []),
    [visible],
  );

  return (
    <Modal
      visible={visible}
      onDismiss={onClose}
      closeAriaLabel="Close map legend"
      header={<Header variant="h2">Map legend</Header>}
      footer={
        <Box float="right">
          <Button onClick={onClose} variant="primary">
            Close
          </Button>
        </Box>
      }
    >
      <SpaceBetween size="m">
        <Box color="text-body-secondary">Lines and outlines take the colour of the power that gave the order.</Box>
        <SpaceBetween size="s">
          {samples.map((sample) => (
            <div key={sample.kind} style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <div style={{ flex: "0 0 120px" }} dangerouslySetInnerHTML={{ __html: sample.svg }} />
              <div>
                <Box fontWeight="bold">{sample.title}</Box>
                <Box color="text-body-secondary">{sample.description}</Box>
              </div>
            </div>
          ))}
        </SpaceBetween>
      </SpaceBetween>
    </Modal>
  );
}
