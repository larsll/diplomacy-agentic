import { useState, type ReactNode } from "react";

import { SplitPanelContext, type SplitPanelContent, type NavigationContent } from "./splitPanelContext";

// Lets any page publish content into the shared AppLayout's split panel and left navigation (Shell
// owns the AppLayout instance, so pages can't render <SplitPanel> directly as a child).
export function SplitPanelProvider({ children }: { children: ReactNode }) {
  const [panel, setPanel] = useState<SplitPanelContent | null>(null);
  const [isOpen, setOpen] = useState(false);
  const [navigationContent, setNavigationContent] = useState<NavigationContent | null>(null);
  return (
    <SplitPanelContext.Provider
      value={{ panel, isOpen, setPanel, setOpen, navigationContent, setNavigationContent }}
    >
      {children}
    </SplitPanelContext.Provider>
  );
}
