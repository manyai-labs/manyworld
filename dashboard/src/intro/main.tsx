import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { Welcome } from "./Welcome";

// The public tour can run on its own, without probing a server or opening a run.
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary label="Manyworld introduction">
      <Welcome />
    </ErrorBoundary>
  </StrictMode>,
);
