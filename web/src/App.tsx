import AppLayout from "@cloudscape-design/components/app-layout";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import HelpPanel from "@cloudscape-design/components/help-panel";
import Button from "@cloudscape-design/components/button";
import SplitPanel from "@cloudscape-design/components/split-panel";
import Spinner from "@cloudscape-design/components/spinner";
import TopNavigation from "@cloudscape-design/components/top-navigation";
import SideNavigation from "@cloudscape-design/components/side-navigation";
import { Component, Suspense, lazy, type ReactNode, useEffect, useState } from "react";
import { BrowserRouter, HashRouter, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";

import {
  STATIC_DATA,
  ensureAuthenticated,
  getUserRole,
  redirectToLogin,
  renewSession,
  signOut,
} from "./auth";
import { SplitPanelProvider } from "./SplitPanelProvider";
import { useSplitPanel } from "./splitPanelContext";
const NewGame = lazy(() => import("./pages/NewGame"));
const GamesList = lazy(() => import("./pages/GamesList"));
const Replay = lazy(() => import("./pages/Replay"));
const Scoreboard = lazy(() => import("./pages/Scoreboard"));
const Showcase = lazy(() => import("./pages/Showcase"));

class RouteErrorBoundary extends Component<{ children: ReactNode }, { hasError: boolean }> {
  state = { hasError: false };

  static getDerivedStateFromError(): { hasError: boolean } {
    return { hasError: true };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div role="alert" style={{ padding: "1rem" }}>
          <p>Unable to load this page. Please reload and try again.</p>
          <Button ariaLabel="Reload page" onClick={() => window.location.reload()} variant="primary">
            Reload
          </Button>
        </div>
      );
    }
    return this.props.children;
  }
}

/** Clear access-denied state shown to authenticated users who have no supported group (issue #118). */
function AccessDenied() {
  return (
    <Box padding="l" textAlign="center">
      <Alert type="error" header="Access denied">
        You are signed in, but your account has not been granted a game group. Ask an operator
        to add you to the <b>GameCreators</b> or <b>GameViewers</b> Cognito group, then sign
        out and back in.
      </Alert>
    </Box>
  );
}

/**
 * Home route (`/`), gated by role (issue #118): creators get the New-game form, viewers are sent
 * to the games list, and users with no supported group see a clear access-denied state. This is a
 * UI mirror of the server-side matrix in lib/api/authz.py — the API still enforces it.
 */
function Home() {
  const role = getUserRole();
  if (role === "creator") return <NewGame />;
  if (role === "viewer") return <Navigate to="/games" replace />;
  // No usable token means the session expired (Shell is renewing it), not that access is denied.
  if (role === null) return <Spinner size="large" />;
  return <AccessDenied />;
}

// Cloudscape's `xl` breakpoint: below it (tablets and phones) there is no room for a side panel next to the content.
const DESKTOP_QUERY = "(min-width: 1120px)";

function Shell() {
  const location = useLocation();
  const navigate = useNavigate();
  const { panel, isOpen, setOpen, toolsContent } = useSplitPanel();
  // The role is stable for the lifetime of the cached token; read it once for nav gating.
  const role = getUserRole();
  const isCreator = role === "creator";
  const [, setSessionVersion] = useState(0);
  // The cached token expired while the app was open: renew it (or sign in again) and re-render
  // with the new role rather than treating the missing token as a missing group.
  useEffect(() => {
    if (role !== null) return;
    void renewSession().then((renewed) => {
      if (renewed) setSessionVersion((version) => version + 1);
    });
  }, [role]);
  // "New game" is creator-only (issue #118); "Games" is available to both roles.
  const navItems = [
    ...(isCreator ? [{ type: "link" as const, text: "New game", href: "/" }] : []),
    { type: "link" as const, text: "Games", href: "/games" },
  ];
  const routeKey = `${location.pathname}${location.search}${location.hash}`;
  // Game views own the full page width, so the side menu collapses by default when a game is open.
  const isGameView = /^\/games\/[^/]+(\/scoreboard)?$/.test(location.pathname);
  // The menu's open state is user-controlled: it starts open on regular pages and collapsed on game
  // pages, but can be toggled either way at any time. We only re-default it when the route changes.
  const [navigationOpen, setNavigationOpen] = useState(!isGameView);
  const [lastGameView, setLastGameView] = useState(isGameView);
  if (isGameView !== lastGameView) {
    // React's "adjust state on prop change" pattern (preferred over a useEffect): the route
    // changed, so re-apply the default (open on regular pages, collapsed on game pages) without
    // clobbering the user's in-route toggles.
    setLastGameView(isGameView);
    setNavigationOpen(!isGameView);
  }
  // A page that publishes tools content (the Replay turn list) is only useful if the viewer can see
  // it, so open the panel when it first appears — unless the screen is too narrow to share.
  const hasToolsContent = toolsContent !== null;
  const [lastHasToolsContent, setLastHasToolsContent] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  if (hasToolsContent !== lastHasToolsContent) {
    setLastHasToolsContent(hasToolsContent);
    setToolsOpen(hasToolsContent && !!window.matchMedia?.(DESKTOP_QUERY).matches);
  }
  return (
    <>
      <TopNavigation
        identity={{ href: "/", title: "AI Diplomacy", onFollow: (event) => {
          event.preventDefault();
          navigate("/");
        } }}
        utilities={STATIC_DATA ? [] : [{ type: "button", text: "Sign out", onClick: signOut }]}
      />
      <AppLayout
        navigationHide={STATIC_DATA}
        navigation={
          <SideNavigation
            header={{ text: "Menu", href: "/" }}
            activeHref={window.location.pathname}
            items={navItems}
            onFollow={(event) => {
              event.preventDefault();
              navigate(event.detail.href);
            }}
          />
        }
        navigationOpen={navigationOpen}
        onNavigationChange={({ detail }) => setNavigationOpen(detail.open)}
        toolsHide={toolsContent === null}
        tools={toolsContent ? <HelpPanel header={<h2>{toolsContent.header}</h2>}>{toolsContent.body}</HelpPanel> : undefined}
        toolsOpen={toolsOpen}
        onToolsChange={({ detail }) => setToolsOpen(detail.open)}
        splitPanelOpen={isOpen && panel !== null}
        onSplitPanelToggle={({ detail }) => setOpen(detail.open)}
        splitPanel={panel ? <SplitPanel header={panel.header}>{panel.body}</SplitPanel> : undefined}
        // The split panel is used for the score at the bottom of the page.
        splitPanelPreferences={{ position: "bottom" }}
        contentType="cards"
        content={
          <RouteErrorBoundary key={routeKey}>
            <Suspense fallback={<Spinner size="large" />}>
              <Routes>
                <Route path="/" element={STATIC_DATA ? <Showcase /> : <Home />} />
                <Route path="/games" element={STATIC_DATA ? <Navigate to="/" replace /> : <GamesList />} />
                <Route path="/games/:gameId" element={<Replay />} />
                <Route path="/games/:gameId/scoreboard" element={<Scoreboard />} />
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </Suspense>
          </RouteErrorBoundary>
        }
      />
    </>
  );
}

export default function App() {
  const [authenticated, setAuthenticated] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  useEffect(() => {
    ensureAuthenticated()
      .then(() => setAuthenticated(true))
      .catch((error) => {
        setAuthError(error instanceof Error ? error.message : "Sign-in failed.");
      });
  }, []);

  if (authError) {
    return (
      <Box padding="l" textAlign="center">
        <Alert
          type="error"
          header="Sign-in failed"
          action={<Button onClick={() => void redirectToLogin()}>Sign in again</Button>}
        >
          {authError}
        </Alert>
      </Box>
    );
  }
  if (!authenticated) return <Spinner size="large" />;

  // Hash routes keep static hosting (GitHub Pages) free of server-side rewrites.
  const Router = STATIC_DATA ? HashRouter : BrowserRouter;
  return (
    <Router>
      <SplitPanelProvider>
        <Shell />
      </SplitPanelProvider>
    </Router>
  );
}
