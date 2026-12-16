import { useModalFocus } from "./useModalFocus";

export function Panel({ title, eyebrow, action, className = "", children }) {
  return (
    <section className={`panel min-w-0 overflow-hidden ${className}`}>
      <div className="panel-header">
        <div className="min-w-0">
          {eyebrow && <div className="eyebrow mb-1">{eyebrow}</div>}
          <h2 className="truncate text-sm font-semibold tracking-wide text-[var(--ae-text-hi)]">
            {title}
          </h2>
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

export function SectionTitle({ index, title, description }) {
  return (
    <div className="col-span-full mt-5 flex items-end gap-4 first:mt-0">
      <div>
        <div className="eyebrow">{String(index).padStart(2, "0")} / Observatory</div>
        <h2 className="mt-1 font-[var(--ae-font-display)] text-lg font-semibold tracking-tight text-[var(--ae-text-hi)]">
          {title}
        </h2>
      </div>
      <div className="mb-2 hidden h-px flex-1 bg-[var(--ae-divider)] md:block" />
      <p className="mb-0.5 hidden max-w-xl text-right text-xs leading-relaxed text-[var(--ae-text-2)] lg:block">
        {description}
      </p>
    </div>
  );
}

export function Empty({ children, text }) {
  return (
    <div className="p-5 text-sm leading-relaxed text-[var(--ae-text-2)]">
      {children ?? text ?? "Nothing recorded yet."}
    </div>
  );
}

export function Badge({ children, tone = "neutral" }) {
  const tones = {
    neutral: "cw-pill cw-pill--neutral",
    good: "cw-pill cw-pill--pos",
    warn: "cw-pill cw-pill--caution",
    bad: "cw-pill cw-pill--neg",
    accent: "cw-pill cw-pill--accent",
    cyan: "cw-pill cw-pill--cyan",
  };
  return <span className={tones[tone] ?? tones.neutral}>{children}</span>;
}

export function Modal({ title, onClose, children, wide = false }) {
  const dialogRef = useModalFocus({ onEscape: onClose });
  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={event => {
      if (event.target === event.currentTarget) onClose();
    }}>
      <section ref={dialogRef} className={`modal ${wide ? "!w-[min(100%,1180px)]" : ""}`}
        role="dialog" aria-modal="true" aria-label={title} tabIndex={-1}>
        <header className="flex items-center justify-between border-b border-[var(--ae-divider)] bg-[var(--ae-surface-2)] px-4 py-3">
          <h2 className="font-[var(--ae-font-display)] text-base font-semibold text-[var(--ae-text-hi)]">
            {title}
          </h2>
          <button type="button" className="button cw-btn cw-btn--sm" onClick={onClose} aria-label={`Close ${title}`}>
            Close
          </button>
        </header>
        <div className="scrollbar max-h-[calc(90vh-4rem)] overflow-y-auto bg-[var(--ae-surface-1)] p-4 text-[var(--ae-text)]">
          {children}
        </div>
      </section>
    </div>
  );
}
