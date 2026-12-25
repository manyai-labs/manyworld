import type { ReactNode } from "react";
import { useModalFocus } from "./useModalFocus";

export function CityDetailPanel({
  title,
  children,
  onClose,
}: {
  title: string;
  children: ReactNode;
  onClose: () => void;
}) {
  const ref = useModalFocus({ onEscape: onClose });
  return (
    <div
      className="city-panel-backdrop"
      onMouseDown={(e) => {
        if (e.currentTarget === e.target) onClose();
      }}
    >
      <section
        className="city-detail-panel"
        role="dialog"
        aria-modal="true"
        aria-label={`${title} in City`}
        ref={ref}
        tabIndex={-1}
      >
        <header className="city-panel-heading">
          <div>
            <p className="world-os-kicker">City details</p>
            <h2>{title}</h2>
          </div>
          <button type="button" onClick={onClose}>
            Back to City · Esc
          </button>
        </header>
        {children}
      </section>
    </div>
  );
}
