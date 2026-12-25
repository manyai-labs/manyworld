/**
 * Pure erasable-TypeScript pagination helpers (directly importable from Node v24 tests).
 */

export interface PaginatedSlice<T> {
  page: number;
  pageCount: number;
  pageItems: readonly T[];
  startIndex: number;
  endIndex: number;
  total: number;
  hasPrev: boolean;
  hasNext: boolean;
}

export function normalizePageSize(pageSize: number, fallback = 40): number {
  if (!Number.isFinite(pageSize) || pageSize < 1) return Math.max(1, Math.floor(fallback));
  return Math.floor(pageSize);
}

export function clampPage(page: number, total: number, pageSize: number): number {
  const safeSize = normalizePageSize(pageSize);
  const pageCount = Math.max(1, Math.ceil(Math.max(0, total) / safeSize));
  if (!Number.isFinite(page) || page <= 0) return 0;
  return Math.min(Math.floor(page), pageCount - 1);
}

export function paginateSlice<T>(
  items: readonly T[],
  requestedPage: number,
  pageSize = 40,
): PaginatedSlice<T> {
  const safeSize = normalizePageSize(pageSize);
  const total = items.length;
  const pageCount = Math.max(1, Math.ceil(total / safeSize));
  const page = clampPage(requestedPage, total, safeSize);
  const startIndex = total === 0 ? 0 : page * safeSize;
  const endIndex = Math.min(total, startIndex + safeSize);
  return {
    page,
    pageCount,
    pageItems: items.slice(startIndex, endIndex),
    startIndex,
    endIndex,
    total,
    hasPrev: page > 0,
    hasNext: page + 1 < pageCount,
  };
}
