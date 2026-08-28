import { useEffect, useState } from "react";
import AppLayout from "@cloudscape-design/components/app-layout";
import Spinner from "@cloudscape-design/components/spinner";
import TopNavigation from "@cloudscape-design/components/top-navigation";
import SideNavigation from "@cloudscape-design/components/side-navigation";
import { BrowserRouter, Navigate, Route, Routes, useNavigate } from "react-router-dom";

import { ensureAuthenticated, signOut } from "./auth";
import NewGame from "./pages/NewGame";
import GamesList from "./pages/GamesList";
import Replay from "./pages/Replay";
import Scoreboard from "./pages/Scoreboard";

function Shell() {
  const navigate = useNavigate();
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
        content={
          <Routes>
            <Route path="/" element={<NewGame />} />
            <Route path="/games" element={<GamesList />} />
            <Route path="/games/:gameId" element={<Replay />} />
            <Route path="/games/:gameId/scoreboard" element={<Scoreboard />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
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
      <Shell />
    </BrowserRouter>
  );
}
