import { Component, type ErrorInfo, type ReactNode } from "react";
import { useRouteError } from "react-router";
import { clientLog } from "../logging.js";

export interface ErrorBoundaryProps {
  children: ReactNode;
  label?: string;
  resetKey?: string | number | null;
  compact?: boolean;
}

interface ErrorBoundaryState {
  error: Error | null;
}

function formatErrorMessage(error: unknown): string {
  if (error instanceof Error && error.message.trim()) return error.message;
  if (typeof error === "string" && error.trim()) return error;
  return "An unexpected rendering error occurred.";
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    clientLog(
      "dashboard.ui.render_error",
      {
        boundary: this.props.label || "application",
        error_type: error?.name || "Error",
        error: formatErrorMessage(error),
        component_stack_depth: info?.componentStack
          ? info.componentStack.trim().split("\n").length
          : 0,
      },
      "error",
    );
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps): void {
    if (this.state.error !== null && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null });
    }
  }

  private handleReset = (): void => {
    this.setState({ error: null });
  };

  render(): ReactNode {
    if (this.state.error === null) {
      return this.props.children;
    }
    const heading = this.props.label
      ? `${this.props.label} could not be rendered`
      : "This view could not be rendered";
    return (
      <div
        role="alert"
        style={{
          margin: this.props.compact ? "0.75rem 0" : "2rem auto",
          maxWidth: this.props.compact ? "100%" : "40rem",
          padding: this.props.compact ? "1rem" : "1.5rem",
          borderRadius: "12px",
          border: "1px solid var(--ae-border, #5a6574)",
          background: "var(--ae-surface-1, #161a21)",
          color: "var(--ae-text-hi, #eef1f6)",
          fontFamily: "inherit",
        }}
      >
        <p style={{ margin: 0, fontWeight: 600, fontSize: "0.95rem" }}>{heading}</p>
        <p
          style={{
            margin: "0.5rem 0 1rem",
            color: "var(--ae-text-2, #98a1af)",
            fontSize: "0.85rem",
            lineHeight: 1.5,
          }}
        >
          {formatErrorMessage(this.state.error)}
        </p>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem" }}>
          <button
            type="button"
            onClick={this.handleReset}
            style={{
              padding: "0.45rem 0.9rem",
              borderRadius: "8px",
              border: "1px solid var(--ae-border, #5a6574)",
              background: "var(--ae-surface-2, #1c212a)",
              color: "var(--ae-text-hi, #eef1f6)",
              cursor: "pointer",
              fontSize: "0.85rem",
            }}
          >
            Try again
          </button>
          <button
            type="button"
            onClick={() => window.location.reload()}
            style={{
              padding: "0.45rem 0.9rem",
              borderRadius: "8px",
              border: "1px solid var(--ae-border-soft, #333b47)",
              background: "transparent",
              color: "var(--ae-text-2, #98a1af)",
              cursor: "pointer",
              fontSize: "0.85rem",
            }}
          >
            Reload page
          </button>
        </div>
      </div>
    );
  }
}

export function RouteErrorFallback({ label = "Page" }: { label?: string }) {
  const error = useRouteError();
  return (
    <div
      role="alert"
      style={{
        margin: "2rem auto",
        maxWidth: "40rem",
        padding: "1.5rem",
        borderRadius: "12px",
        border: "1px solid var(--ae-border, #5a6574)",
        background: "var(--ae-surface-1, #161a21)",
        color: "var(--ae-text-hi, #eef1f6)",
      }}
    >
      <p style={{ margin: 0, fontWeight: 600, fontSize: "0.95rem" }}>
        {label} encountered an error
      </p>
      <p
        style={{
          margin: "0.5rem 0 1rem",
          color: "var(--ae-text-2, #98a1af)",
          fontSize: "0.85rem",
          lineHeight: 1.5,
        }}
      >
        {formatErrorMessage(error)}
      </p>
      <button
        type="button"
        onClick={() => window.location.reload()}
        style={{
          padding: "0.45rem 0.9rem",
          borderRadius: "8px",
          border: "1px solid var(--ae-border, #5a6574)",
          background: "var(--ae-surface-2, #1c212a)",
          color: "var(--ae-text-hi, #eef1f6)",
          cursor: "pointer",
          fontSize: "0.85rem",
        }}
      >
        Reload page
      </button>
    </div>
  );
}
