import { Suspense, lazy, useEffect, useState } from "react";
import AppLayout from "@cloudscape-design/components/app-layout";
import SplitPanel from "@cloudscape-design/components/split-panel";
import Spinner from "@cloudscape-design/components/spinner";
import TopNavigation from "@cloudscape-design/components/top-navigation";
import SideNavigation from "@cloudscape-design/components/side-navigation";
import { BrowserRouter, Navigate, Route, Routes, useNavigate } from "react-router-dom";

import { ensureAuthenticated, signOut } from "./auth";
import { SplitPanelProvider } from "./SplitPanelProvider";
import { useSplitPanel } from "./splitPanelContext";
const NewGame = lazy(() => import("./pages/NewGame"));
const GamesList = lazy(() => import("./pages/GamesList"));
const Replay = lazy(() => import("./pages/Replay"));
const Scoreboard = lazy(() => import("./pages/Scoreboard"));

function Shell() {
  const navigate = useNavigate();
  const { panel, isOpen, setOpen } = useSplitPanel();
  return (
    <>
      <TopNavigation
        identity={{ href: "/", title: "AI Diplomacy" }}
        utilities={[{ type: "button", text: "Sign out", onClick: signOut }]}
      />
      <AppLayout
        navigation={
          <SideNavigation
            activeHref={window.location.pathname}
            items={[
              { type: "link", text: "New game", href: "/" },
              { type: "link", text: "Games", href: "/games" },
            ]}
            onFollow={(event) => {
              event.preventDefault();
              navigate(event.detail.href);
            }}
          />
        }
        toolsHide
        splitPanelOpen={isOpen && panel !== null}
        onSplitPanelToggle={({ detail }) => setOpen(detail.open)}
        splitPanel={panel ? <SplitPanel header={panel.header}>{panel.body}</SplitPanel> : undefined}
        content={
          <Suspense fallback={<Spinner size="large" />}>
            <Routes>
              <Route path="/" element={<NewGame />} />
              <Route path="/games" element={<GamesList />} />
              <Route path="/games/:gameId" element={<Replay />} />
              <Route path="/games/:gameId/scoreboard" element={<Scoreboard />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Suspense>
        }
      />
    </>
  );
}

export default function App() {
  const [authenticated, setAuthenticated] = useState(false);

  useEffect(() => {
    ensureAuthenticated().then(() => setAuthenticated(true));
  }, []);

  if (!authenticated) return <Spinner size="large" />;

  return (
    <BrowserRouter>
      <SplitPanelProvider>
        <Shell />
      </SplitPanelProvider>
    </BrowserRouter>
  );
}
