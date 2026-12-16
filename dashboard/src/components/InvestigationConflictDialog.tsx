import { useRef, type RefObject } from "react";
import { investigationTitleError } from "../workspaces/investigationState";
import { useModalFocus } from "./useModalFocus";

type InvestigationConflictDialogProps = {
  draftTitle: string;
  serverTitle: string;
  serverVersion: number;
  pending: boolean;
  canSaveAsNew?: boolean;
  returnFocusRef?: RefObject<HTMLInputElement | null>;
  onReload(): void;
  onSaveAsNew(): void;
  onContinue(): void;
};

export function InvestigationConflictDialog({
  draftTitle, serverTitle, serverVersion, pending, canSaveAsNew = true, returnFocusRef,
  onReload, onSaveAsNew, onContinue,
}: InvestigationConflictDialogProps) {
  const validation = investigationTitleError(draftTitle);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const dialogRef = useModalFocus({
    initialFocusRef: headingRef,
    returnFocusRef,
    onEscape: () => { if (!pending) onContinue(); },
  });

  return <div className="world-os-dialog-backdrop fixed inset-0 z-50 grid place-items-center bg-[#0B121E]/60 p-4">
    <section
      ref={dialogRef}
      className="world-os-dialog world-os-conflict-dialog w-full max-w-xl rounded-[8px] border border-[var(--ae-border,#8FA0AA)] bg-[var(--ae-surface-1,#FAFCFA)] p-5 text-[var(--ae-text,#263A53)]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="investigation-conflict-title"
      tabIndex={-1}
    >
      <p className="world-os-kicker inline-block rounded-[3px] border border-[var(--ae-caution,#B4690E)] bg-[var(--ae-wash-caution,#FDF4E1)] px-2 py-0.5 text-[var(--ae-ink-caution,#6E3F04)]">Optimistic write stopped</p>
      <h3 id="investigation-conflict-title" ref={headingRef} className="mt-2 text-base font-semibold text-[var(--ae-text-hi,#12233F)]" tabIndex={-1}>Investigation changed on the server</h3>
      <div className="world-os-conflict-compare mt-3 grid gap-2.5 sm:grid-cols-2">
        <p className="rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-3 text-xs text-[var(--ae-text-2,#4A5C6E)]">Your draft: <strong className="mt-1 block text-sm text-[var(--ae-text-hi,#12233F)]">{draftTitle}</strong></p>
        <p className="rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-3 text-xs text-[var(--ae-text-2,#4A5C6E)]">Server version {serverVersion}: <strong className="mt-1 block text-sm text-[var(--ae-text-hi,#12233F)]">{serverTitle}</strong></p>
      </div>
      <p className="mt-3 text-xs leading-relaxed text-[var(--ae-text-2,#4A5C6E)]">No automatic merge or overwrite occurred. Evidence and hypotheses stay with the original investigation if you save this title as a new investigation.</p>
      {validation && <p className="world-os-form-error mt-2 rounded-[3px] border border-[var(--ae-neg,#E44732)] bg-[var(--ae-wash-neg,#FCECE9)] px-2.5 py-1.5 text-xs text-[var(--ae-ink-neg,#8F1F12)]" role="alert">{validation}</p>}
      <div className="world-os-dialog-actions mt-4 flex flex-wrap justify-end gap-2">
        <button className="button button-primary whitespace-nowrap" type="button" disabled={pending} onClick={onReload}>Reload server version</button>
        <button className="button whitespace-nowrap" type="button" disabled={pending || !canSaveAsNew || Boolean(validation)} onClick={onSaveAsNew}>Save draft as new investigation</button>
        <button className="button whitespace-nowrap" type="button" disabled={pending} onClick={onContinue}>Continue editing</button>
      </div>
    </section>
  </div>;
}
