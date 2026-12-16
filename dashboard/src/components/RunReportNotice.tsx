export type RunReportState = {
  pause_reason?: { reason?: string; active_tick?: number; phase?: string } | null;
};

export function RunReportNotice({ status }: { status?: RunReportState | null }) {
  const deferred = status?.pause_reason;
  if (deferred?.reason !== "report_deferred_partial_tick") return null;
  return <p
    role="status"
    className="world-os-policy-note rounded-[3px] border border-[var(--ae-caution,#B4690E)] border-l-4 bg-[var(--ae-wash-caution,#FDF4E1)] px-3 py-2 text-xs leading-relaxed text-[var(--ae-ink-caution,#6E3F04)]"
  >
    Run stopped during day {deferred.active_tick ?? "unknown"}
    {deferred.phase ? ` (${deferred.phase})` : ""}. No end-of-run report was generated
    because that day is incomplete. The saved checkpoint is preserved.
  </p>;
}
