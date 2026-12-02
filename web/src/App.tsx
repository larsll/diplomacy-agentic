import AppLayout from "@cloudscape-design/components/app-layout";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import SplitPanel from "@cloudscape-design/components/split-panel";
import Spinner from "@cloudscape-design/components/spinner";
import TopNavigation from "@cloudscape-design/components/top-navigation";
import SpaceBetween from "@cloudscape-design/components/space-between";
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

// Cloudscape's `xl` breakpoint: below it (tablets and phones) there is no room for a side column next to the content.
const DESKTOP_QUERY = "(min-width: 1120px)";

function Shell() {
  const location = useLocation();
  const navigate = useNavigate();
  const { panel, isOpen, setOpen, navigationContent } = useSplitPanel();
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
  const siteLinks = STATIC_DATA
    ? []
    : [
        ...(isCreator ? [{ text: "New game", href: "/", iconName: "add-plus" as const }] : []),
        { text: "Games", href: "/games", iconName: "folder" as const },
      ];
  const routeKey = `${location.pathname}${location.search}${location.hash}`;
  // The left navigation only exists while a page publishes content for it (the Replay turn list).
  // Open it when it first appears — unless the screen is too narrow to share with the content —
  // and leave it to the user afterwards.
  const [navigationOpen, setNavigationOpen] = useState(false);
  const hasNavigationContent = navigationContent !== null;
  const [lastHasNavigationContent, setLastHasNavigationContent] = useState(false);
  if (hasNavigationContent !== lastHasNavigationContent) {
    setLastHasNavigationContent(hasNavigationContent);
    setNavigationOpen(hasNavigationContent && !!window.matchMedia?.(DESKTOP_QUERY).matches);
  }
  return (
    <>
      <TopNavigation
        identity={{ href: "/", title: "AI Diplomacy", onFollow: (event) => {
          event.preventDefault();
          navigate("/");
        } }}
        utilities={[
          ...siteLinks.map(({ text, href, iconName }) => ({
            type: "button" as const,
            text,
            href,
            iconName,
            onClick: (event: CustomEvent) => {
              event.preventDefault();
              navigate(href);
            },
          })),
          ...(STATIC_DATA ? [] : [{ type: "button" as const, text: "Sign out", onClick: signOut }]),
        ]}
      />
      <AppLayout
        navigationHide={navigationContent === null}
        navigation={
          navigationContent ? (
            <Box padding={{ horizontal: "l", vertical: "m" }}>
              <SpaceBetween size="s">
                <Box variant="h2">{navigationContent.header}</Box>
                {navigationContent.body}
              </SpaceBetween>
            </Box>
          ) : undefined
        }
        navigationWidth={340}
        navigationOpen={navigationOpen}
        onNavigationChange={({ detail }) => setNavigationOpen(detail.open)}
        toolsHide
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
