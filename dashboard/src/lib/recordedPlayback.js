/** Elapsed presentation time; never a simulation tick or a world command. */
export function playbackElapsed(clock, now) {
  return clock.elapsed + (clock.startedAt === null ? 0 : Math.max(0, now - clock.startedAt) * clock.speed);
}

/** Accumulate with the OLD speed before changing it, so the day cannot jump. */
export function updatePlayback(clock, { playing, speed }, now) {
  return { elapsed: playbackElapsed(clock, now), startedAt: playing ? now : null,
    speed: [0.5, 1, 2, 4].includes(speed) ? speed : 1 };
}

/** Clamp presentation elapsed time into [0, durationMs]. */
export function clampElapsed(elapsed, durationMs) {
  const max = Number.isFinite(durationMs) && durationMs > 0 ? durationMs : 0;
  const val = Number.isFinite(elapsed) ? elapsed : 0;
  return Math.min(max, Math.max(0, val));
}

/** Seek cleanly without changing playing/speed state. */
export function seekPlayback(clock, targetElapsed, durationMs, now) {
  const clamped = clampElapsed(targetElapsed, durationMs);
  return {
    ...clock,
    elapsed: clamped,
    startedAt: clock.startedAt !== null ? now : null,
  };
}

/** Build sorted, normalized scrub markers from recorded tick events. */
export function buildEventMarkers(events, { maxTick = 1, durationMs = 1 } = {}) {
  if (!Array.isArray(events) || events.length === 0) return [];
  const safeMaxTick = Number.isFinite(maxTick) && maxTick > 0 ? maxTick : 1;
  const safeDuration = Number.isFinite(durationMs) && durationMs > 0 ? durationMs : 1;
  const markers = events
    .filter(ev => ev && Number.isFinite(Number(ev.tick)))
    .map(ev => {
      const tick = Number(ev.tick);
      const frac = Math.min(1, Math.max(0, tick / safeMaxTick));
      return {
        id: ev.id ?? `${tick}:${ev.kind ?? "event"}`,
        tick,
        kind: String(ev.kind ?? "event"),
        label: String(ev.label ?? ev.kind ?? `Tick ${tick}`),
        elapsed: Math.round(frac * safeDuration),
      };
    });
  markers.sort((a, b) => a.elapsed - b.elapsed || a.tick - b.tick || String(a.id).localeCompare(String(b.id)));
  return markers;
}

/** Jump to the previous or next event marker relative to current elapsed. */
export function stepPlaybackToEvent(clock, markers, direction, durationMs, now) {
  if (!Array.isArray(markers) || markers.length === 0) return clock;
  const current = playbackElapsed(clock, now);
  if (direction >= 0) {
    const next = markers.find(m => m.elapsed > current + 1);
    return next ? seekPlayback(clock, next.elapsed, durationMs, now) : clock;
  }
  let prev = null;
  for (let i = markers.length - 1; i >= 0; i -= 1) {
    if (markers[i].elapsed < current - 1) {
      prev = markers[i];
      break;
    }
  }
  return prev ? seekPlayback(clock, prev.elapsed, durationMs, now) : seekPlayback(clock, 0, durationMs, now);
}
