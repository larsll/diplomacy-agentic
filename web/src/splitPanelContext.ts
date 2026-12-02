import { createContext, useContext, type ReactNode } from "react";

export interface SplitPanelContent {
  header: string;
  body: ReactNode;
}

export interface SplitPanelContextValue {
  panel: SplitPanelContent | null;
  isOpen: boolean;
  setPanel: (panel: SplitPanelContent | null) => void;
  setOpen: (open: boolean) => void;
  /** Page-specific content rendered below the links in the left navigation. */
  navigationContent: ReactNode | null;
  setNavigationContent: (content: ReactNode | null) => void;
}

export const SplitPanelContext = createContext<SplitPanelContextValue | undefined>(undefined);

export function useSplitPanel(): SplitPanelContextValue {
  const context = useContext(SplitPanelContext);
  if (!context) throw new Error("useSplitPanel must be used within a SplitPanelProvider");
  return context;
}
