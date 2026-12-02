import { useState, type ReactNode } from "react";

import { SplitPanelContext, type SplitPanelContent, type ToolsContent } from "./splitPanelContext";

// Lets any page publish content into the shared AppLayout's split panel and tools panel (Shell
// owns the AppLayout instance, so pages can't render <SplitPanel> directly as a child).
export function SplitPanelProvider({ children }: { children: ReactNode }) {
  const [panel, setPanel] = useState<SplitPanelContent | null>(null);
  const [isOpen, setOpen] = useState(false);
  const [toolsContent, setToolsContent] = useState<ToolsContent | null>(null);
  return (
    <SplitPanelContext.Provider
      value={{ panel, isOpen, setPanel, setOpen, toolsContent, setToolsContent }}
    >
      {children}
    </SplitPanelContext.Provider>
  );
}
