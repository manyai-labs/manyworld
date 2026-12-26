import { useCallback, useMemo, useRef, useState } from "react";
import { clampPage, normalizePageSize, paginateSlice, type PaginatedSlice } from "./pagination";

export interface UsePaginationResult<T> extends PaginatedSlice<T> {
  setPage: (nextPage: number | ((current: number) => number)) => void;
  next: () => void;
  prev: () => void;
  pageSize: number;
}

/**
 * Zero-dependency client-side pagination hook.
 * Resets synchronously to page 0 whenever `resetKey` changes and clamps if the item list shrinks.
 */
export function usePagination<T>(
  items: readonly T[],
  pageSize = 40,
  resetKey?: string | number | null,
): UsePaginationResult<T> {
  const safeSize = normalizePageSize(pageSize);
  const [pageState, setPageState] = useState<{
    page: number;
    resetKey: string | number | null | undefined;
  }>(() => ({ page: 0, resetKey }));

  const activeRawPage = Object.is(pageState.resetKey, resetKey) ? pageState.page : 0;
  const total = items.length;
  const latestRef = useRef({ total, safeSize, resetKey });
  latestRef.current = { total, safeSize, resetKey };

  const slice = useMemo(
    () => paginateSlice(items, activeRawPage, safeSize),
    [items, activeRawPage, safeSize],
  );

  const setPage = useCallback(
    (nextPage: number | ((current: number) => number)) => {
      const { total: latestTotal, safeSize: latestSize, resetKey: latestResetKey } = latestRef.current;
      setPageState((current) => {
        const base = Object.is(current.resetKey, latestResetKey) ? current.page : 0;
        const clampedCurrent = clampPage(base, latestTotal, latestSize);
        const resolved = typeof nextPage === "function" ? nextPage(clampedCurrent) : nextPage;
        return {
          page: clampPage(resolved, latestTotal, latestSize),
          resetKey: latestResetKey,
        };
      });
    },
    [],
  );

  const next = useCallback(() => {
    setPage((current) => current + 1);
  }, [setPage]);

  const prev = useCallback(() => {
    setPage((current) => current - 1);
  }, [setPage]);

  return {
    ...slice,
    setPage,
    next,
    prev,
    pageSize: safeSize,
  };
}
