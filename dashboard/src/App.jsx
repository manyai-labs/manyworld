import { lazy, Suspense, useEffect } from "react";
import { BootShell } from "./components/BootShell";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { useHostedMode } from "./hooks/useHostedMode";
import { Route, Routes } from "react-router";

const LazyHostedShell = lazy(() =>
  import("./components/HostedShell").then((mod) => ({ default: mod.HostedShell })),
);
const LazyWorldOSApp = lazy(() =>
  import("./app/WorldOSApp").then((mod) => ({ default: mod.WorldOSApp })),
);
const LazyLocalCityHome = lazy(() =>
  import("./app/LocalCityHome").then((mod) => ({ default: mod.LocalCityHome })),
);

function HostedShell(props) {
  return (
    <ErrorBoundary label="Hosted observatory">
      <Suspense fallback={<BootShell />}>
        <LazyHostedShell {...props} />
      </Suspense>
    </ErrorBoundary>
  );
}

export function LocalRoutes() {
  return (
    <ErrorBoundary label="Observatory route">
      <Suspense fallback={<BootShell />}>
        <Routes>
          <Route path="/runs/:runId/*" element={<LazyWorldOSApp />} />
          <Route path="/commons/*" element={<LazyLocalCityHome destination="commons" />} />
          <Route path="/observatory" element={<LazyLocalCityHome />} />
          <Route path="*" element={<LazyLocalCityHome />} />
        </Routes>
      </Suspense>
    </ErrorBoundary>
  );
}

export default function App({ localRouter = null, renderLocalRouter = null } = {}) {
  const mode = useHostedMode();
  useEffect(() => {
    if (typeof window === "undefined") return;
    const { pathname, search } = window.location;
    if (!pathname.startsWith("/runs/")) return;
    void import("./app/WorldOSApp").catch(() => {});
    if (/\/world(?:\/|$)/.test(pathname)) {
      void import("./workspaces/WorldWorkspace").catch(() => {});
    }
    const qs = new URLSearchParams(search);
    if (qs.get("view") === "3d" || qs.get("cityView") === "3d") {
      void import("./city/CityViewport").catch(() => {});
    }
  }, []);
  // Hosted mode is only ever entered on a confirmed, valid hosted config, so its
  // shell and API routing can never be reached by presumption alone.
  if (mode.hosted) return <HostedShell config={mode.config} />;
  // `/runs/*` and `/commons/*` documents are only served by the local server, so
  // the local shell is correct before the probe answers. `"/"` is ambiguous and
  // waits behind real chrome rather than a blank page.
  if (mode.loading && mode.presumed !== "local") return <BootShell />;
  // A probe that failed for good (network error, 5xx, an unrecognised document)
  // proves nothing about "/": mounting the local observatory there would put the
  // wrong app on a hosted origin, so the boot chrome stays and says why.
  if (mode.error && mode.presumed !== "local") return <BootShell error={mode.error} />;
  return localRouter && renderLocalRouter ? renderLocalRouter(localRouter) : <LocalRoutes />;
}
