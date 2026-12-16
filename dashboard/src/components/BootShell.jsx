/**
 * First paint for the one case the URL cannot resolve on its own.
 *
 * At `"/"` the local observatory and the hosted sign-in page are served from a
 * byte-identical document, so the shell that belongs there is only known once
 * `/api/v2/mode` answers.  Until then this renders the app's real chrome —
 * brand, title and an announced pending state — instead of a blank page.
 *
 * Drawn strictly from the paired Civic Weather Room `--ae-*` token ladder so
 * both daylit light default and dark parity render cleanly with zero flash.
 * It deliberately shows no world data: nothing here is a placeholder value.
 *
 * When the probe has failed for good (`error`), the same chrome stays up and
 * says so.  Mounting either shell on a guess would be worse: the local
 * observatory on a hosted origin is the wrong app, not a degraded one.
 */
export function BootShell({ error = "" }) {
  if (error) {
    return <main className="cw-boot-page">
      <section className="cw-card cw-boot-card">
        <p className="eyebrow text-[var(--ae-accent)]">
          Manyworld
        </p>
        <h1>
          City
        </h1>
        <p role="alert" className="world-os-error mt-4 mb-0 text-sm leading-relaxed">
          The server did not say which deployment this is ({error}), so no
          workspace was opened. Reload to ask again.
        </p>
      </section>
    </main>;
  }
  return <main
    className="cw-boot-page"
    aria-busy="true"
  >
    <div className="mx-auto flex w-full max-w-3xl flex-col justify-center gap-6">
      <div className="cw-card cw-boot-card w-full">
        <p className="eyebrow text-[var(--ae-accent)]">
          Manyworld
        </p>
        <h1>
          Observatory
        </h1>
        <p role="status" className="mt-3 text-sm leading-relaxed text-[var(--ae-text-2)]">
          Opening this workspace. The server is being asked which deployment this
          is; the observatory appears as soon as it answers.
        </p>
      </div>
      {/* Unlabelled on purpose: "/" may resolve to either shell, so the skeleton
          names no section and states no value it has not received. */}
      <div className="grid gap-3 sm:grid-cols-3" aria-hidden="true">
        {[0, 1, 2].map(index => <div
          key={index}
          className="cw-card p-4"
        >
          <div className="h-2 w-1/3 animate-pulse rounded-[3px] bg-[var(--ae-skeleton)]" />
          <div className="mt-4 h-2 w-full animate-pulse rounded-[3px] bg-[var(--ae-skeleton)]" />
          <div className="mt-2 h-2 w-2/3 animate-pulse rounded-[3px] bg-[var(--ae-skeleton-dim)]" />
        </div>)}
      </div>
    </div>
  </main>;
}
