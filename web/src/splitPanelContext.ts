import { createContext, useContext, type ReactNode } from "react";

export interface SplitPanelContent {
  header: string;
  body: ReactNode;
}

export interface NavigationContent {
  header: string;
  body: ReactNode;
}

export interface SplitPanelContextValue {
  panel: SplitPanelContent | null;
  isOpen: boolean;
  setPanel: (panel: SplitPanelContent | null) => void;
  setOpen: (open: boolean) => void;
  /** Page-specific content shown in the left navigation panel; the panel is hidden while a page publishes none. */
  navigationContent: NavigationContent | null;
  setNavigationContent: (content: NavigationContent | null) => void;
}

export const SplitPanelContext = createContext<SplitPanelContextValue | undefined>(undefined);

export function useSplitPanel(): SplitPanelContextValue {
  const context = useContext(SplitPanelContext);
  if (!context) throw new Error("useSplitPanel must be used within a SplitPanelProvider");
  return context;
}
