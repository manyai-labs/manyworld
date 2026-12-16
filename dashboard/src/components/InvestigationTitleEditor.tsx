import type { RefObject } from "react";
import {
  investigationTitleError, normalizedInvestigationTitle,
} from "../workspaces/investigationState";

type InvestigationTitleEditorProps = {
  title: string;
  serverTitle: string;
  version: number;
  pending: boolean;
  mutationReady?: boolean;
  blocked?: boolean;
  error: string;
  inputRef?: RefObject<HTMLInputElement | null>;
  onChange(title: string): void;
  onSave(): void;
  onCancel(): void;
};

export function InvestigationTitleEditor({
  title, serverTitle, version, pending, mutationReady = true, blocked = false,
  error, inputRef, onChange, onSave, onCancel,
}: InvestigationTitleEditorProps) {
  const validation = investigationTitleError(title);
  const unchanged = normalizedInvestigationTitle(title)
    === normalizedInvestigationTitle(serverTitle);
  const hasError = Boolean(validation || error);
  return <form
    className="world-os-title-editor mt-3 rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-3"
    onSubmit={event => {
      event.preventDefault();
      if (!validation && !unchanged && !pending && mutationReady && !blocked) onSave();
    }}
  >
    <label htmlFor="investigation-title" className="mb-1.5 block font-mono text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--ae-text-3,#526476)]">Investigation title</label>
    <div className="world-os-title-editor__row grid grid-cols-[minmax(0,1fr)_auto_auto] gap-2">
      <input
        id="investigation-title"
        ref={inputRef}
        value={title}
        maxLength={160}
        aria-describedby="investigation-title-guidance"
        aria-invalid={hasError}
        className="min-h-[36px] min-w-0 rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-2.5 py-1.5 text-sm text-[var(--ae-text-hi,#12233F)] focus-visible:outline-2 focus-visible:outline-[var(--ae-focus,#2457D6)] focus-visible:outline-offset-2"
        onChange={event => onChange(event.target.value)}
      />
      <button
        className="button button-primary whitespace-nowrap"
        type="submit"
        disabled={Boolean(validation) || unchanged || pending || !mutationReady || blocked}
      >Save</button>
      <button
        className="button whitespace-nowrap"
        type="button"
        disabled={unchanged || pending}
        onClick={onCancel}
      >Cancel</button>
    </div>
    <div
      id="investigation-title-guidance"
      className={hasError
        ? "world-os-form-error mt-2 rounded-[3px] border border-[var(--ae-neg,#E44732)] bg-[var(--ae-wash-neg,#FCECE9)] px-2.5 py-1.5 text-xs text-[var(--ae-ink-neg,#8F1F12)]"
        : "world-os-form-guidance mt-2 text-xs text-[var(--ae-text-2,#4A5C6E)]"}
      role={hasError ? "alert" : undefined}
    >
      {error || validation || (!mutationReady
        ? "Operator authorization is loading; saving is temporarily disabled."
        : blocked
        ? "Resolve the server version conflict before saving this draft."
        : pending
          ? "Saving…"
          : `Saved as version ${version}. Titles are limited to 160 characters.`)}
    </div>
  </form>;
}
