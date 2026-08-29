import { useState, type ReactNode } from "react";

import { SplitPanelContext, type SplitPanelContent } from "./splitPanelContext";

// Lets any page publish content into the shared AppLayout's split panel (Shell owns the
// AppLayout instance, so pages can't render <SplitPanel> directly as a child).
export function SplitPanelProvider({ children }: { children: ReactNode }) {
  const [panel, setPanel] = useState<SplitPanelContent | null>(null);
  const [isOpen, setOpen] = useState(false);
  return (
    <SplitPanelContext.Provider value={{ panel, isOpen, setPanel, setOpen }}>{children}</SplitPanelContext.Provider>
  );
}
