import { useCallback, useEffect, useState } from "react";

/**
 * Theme lives on the document element as data-theme, which is what
 * src/design/tokens.css keys its light default and dark parity ladder on.
 * Light is the daylit Civic Weather Room default.
 *
 * Storage stays strictly inside this TypeScript module (never .js/.jsx).
 */
export type Theme = "light" | "dark";

const STORAGE_KEY = "ae-theme";

function readTheme(): Theme {
  if (typeof document === "undefined") return "light";
  const attribute = document.documentElement.getAttribute("data-theme");
  if (attribute === "light" || attribute === "dark") return attribute;
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored === "light" || stored === "dark") return stored;
  } catch {
    /* storage is unavailable; fall through to the light default */
  }
  return "light";
}

function syncRootTheme(root: HTMLElement | null, theme: Theme) {
  if (!root) return;
  root.setAttribute("data-theme", theme);
  if ("dataset" in root && root.dataset) {
    root.dataset.theme = theme;
  }
}

/**
 * Apply the stored preference (defaulting to daylit "light") before the first
 * render. main.jsx calls this once ahead of createRoot so the attribute the
 * token ladder keys on is present on the very first paint without inline
 * scripts (forbidden by the hosted CSP).
 */
export function applyStoredTheme(
  root: HTMLElement | null = typeof document === "undefined" ? null : document.documentElement,
): Theme {
  const theme = readTheme();
  syncRootTheme(root, theme);
  return theme;
}

export function useTheme(): {
  theme: Theme;
  toggleTheme(): void;
  setTheme(next: Theme): void;
} {
  const [theme, setTheme] = useState<Theme>(readTheme);

  useEffect(() => {
    syncRootTheme(document.documentElement, theme);
    try {
      window.localStorage.setItem(STORAGE_KEY, theme);
    } catch {
      /* storage is unavailable; the attribute is still applied for this session */
    }
  }, [theme]);

  const toggleTheme = useCallback(
    () => setTheme(current => (current === "dark" ? "light" : "dark")),
    [],
  );

  return { theme, toggleTheme, setTheme };
}
