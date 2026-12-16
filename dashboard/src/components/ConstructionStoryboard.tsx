import { useId } from "react";

export type ConstructionVisualStage = "site" | "foundation" | "frame" | "shell" | "completed";

export const CONSTRUCTION_STAGES: Array<{
  key: Exclude<ConstructionVisualStage, "site">;
  label: string;
  description: string;
}> = [
  { key: "foundation", label: "Foundation", description: "Building has begun below one third of required work." },
  { key: "frame", label: "Frame", description: "At least one third of required work is stored." },
  { key: "shell", label: "Shell", description: "At least two thirds of required work is stored." },
  { key: "completed", label: "Complete", description: "All work is stored and the operational place exists." },
];

export function normalizeConstructionStage(value: string | null | undefined): ConstructionVisualStage {
  const stage = String(value || "").toLowerCase();
  if (stage === "completed") return "completed";
  if (stage === "shell") return "shell";
  if (stage === "frame") return "frame";
  if (stage === "foundation" || stage === "building") return "foundation";
  return "site";
}

export function constructionStageIndex(value: string | null | undefined) {
  const normalized = normalizeConstructionStage(value);
  return CONSTRUCTION_STAGES.findIndex(stage => stage.key === normalized);
}

type ConstructionStageArtProps = {
  stage: ConstructionVisualStage;
  compact?: boolean;
};

export function ConstructionStageArt({ stage, compact = false }: ConstructionStageArtProps) {
  const rawId = useId().replaceAll(":", "");
  const gridId = `grid-${rawId}`;
  const hasFoundation = stage !== "site";
  const hasFrame = ["frame", "shell", "completed"].includes(stage);
  const hasShell = ["shell", "completed"].includes(stage);
  const isComplete = stage === "completed";

  return <svg
    className={`cw-construction-art${compact ? " cw-construction-art--compact" : ""}`}
    style={{ display: "block", width: "100%", height: compact ? "58px" : "152px" }}
    viewBox="0 0 240 170"
    role="img"
    aria-label={`${stage} construction geometry`}
  >
    <defs>
      <pattern id={gridId} width="16" height="16" patternUnits="userSpaceOnUse">
        <path d="M 16 0 L 0 0 0 16" fill="none" stroke="var(--ae-border-soft, #C8D0D3)" strokeWidth="0.6" opacity="0.55" />
      </pattern>
    </defs>
    <rect width="240" height="170" fill="var(--ae-surface-2, #E5ECE9)" />
    <rect width="240" height="170" fill={`url(#${gridId})`} />
    <path d="M19 117l94-53 109 56-97 46z" fill="var(--ae-surface-1, #FAFCFA)" stroke="var(--ae-border, #8FA0AA)" strokeWidth="1.5" />
    <path d="M35 117l79-43 90 46-81 37z" fill="var(--ae-surface-3, #F3F6F4)" stroke="var(--ae-border-soft, #C8D0D3)" strokeWidth="1" />
    <path d="M41 111l75-38 80 41-75 35z" fill="none" stroke="var(--ae-border, #8FA0AA)" strokeDasharray="4 4" opacity={stage === "site" ? 1 : .45} />
    {stage === "site" && <>
      <path d="M66 113l52-27 55 29-53 25z" fill="var(--ae-wash-cyan, #E4F4F4)" stroke="var(--ae-cyan, #48AEB0)" strokeWidth="2" strokeDasharray="6 4" />
      <path d="M118 86v54M66 113l107 2" stroke="var(--ae-cyan, #48AEB0)" strokeWidth="1" opacity=".65" />
      <circle cx="119" cy="113" r="6" fill="var(--ae-cyan, #48AEB0)" />
    </>}
    {hasFoundation && <>
      <path d="M64 119l55-30 58 30-57 28z" fill="var(--ae-surface-2, #E5ECE9)" stroke="var(--ae-text-3, #526476)" strokeWidth="1.5" />
      <path d="M64 119v8l56 29 57-29v-8l-57 28z" fill="var(--ae-border, #8FA0AA)" />
      <path d="M74 117l45-23 47 24-46 23z" fill="var(--ae-surface-1, #FAFCFA)" stroke="var(--ae-border, #8FA0AA)" />
      <path d="M91 107v29M119 94v47M145 107v28M74 117l92 1" stroke="var(--ae-border-soft, #C8D0D3)" strokeWidth="1" />
    </>}
    {hasFrame && <g fill="none" stroke="var(--ae-caution, #B4690E)" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="M75 117V68M119 141V88M166 118V67" />
      <path d="M75 68l44-24 47 23-47 22zM75 92l44-24 47 23M75 117l44-29 47 30" />
      <path d="M85 63l34-31 37 31M119 32v56" />
      <path d="M87 111V80M101 104V72M136 103V72M151 111V80" strokeWidth="2.2" />
    </g>}
    {hasShell && <>
      <path d="M75 69l44 21v51l-44-23z" fill="var(--ae-surface-1, #FAFCFA)" stroke="var(--ae-border, #8FA0AA)" strokeWidth="1.4" />
      <path d="M119 90l47-23v51l-47 23z" fill="var(--ae-surface-2, #E5ECE9)" stroke="var(--ae-border, #8FA0AA)" strokeWidth="1.4" />
      <path d="M75 69l44-37 47 35-47 23z" fill="var(--ae-accent, #2457D6)" fillOpacity=".86" stroke="var(--ae-text-hi, #12233F)" strokeWidth="1.5" />
      <path d="M84 83l23 11v17L84 100zM132 91l21-10v18l-21 10z" fill="var(--ae-wash-accent, #EAF0FC)" stroke="var(--ae-accent, #2457D6)" strokeWidth="1.2" />
      <path d="M103 132v-24l14 7v23" fill="var(--ae-text-2, #4A5C6E)" />
    </>}
    {isComplete && <>
      <path d="M73 69l46-39 50 37-3 5-47-34-43 36z" fill="var(--ae-text-hi, #12233F)" opacity=".85" />
      <path d="M77 119l42 22 47-23v8l-47 24-42-22z" fill="var(--ae-border, #8FA0AA)" opacity=".7" />
      <g fill="var(--ae-pos-dot, #B7D64A)" stroke="var(--ae-pos, #6A8418)" strokeWidth="1.2"><circle cx="55" cy="111" r="8" /><circle cx="181" cy="109" r="9" /></g>
      <g stroke="var(--ae-text-2, #4A5C6E)" strokeWidth="3" strokeLinecap="round"><path d="M55 119v16M181 118v16" /></g>
      <path d="M123 146l17 9-28 13-17-9z" fill="var(--ae-border-soft, #C8D0D3)" stroke="var(--ae-border, #8FA0AA)" strokeWidth="1" />
    </>}
  </svg>;
}

type ConstructionStoryboardProps = {
  stage: string;
  lifecycle: string;
};

export function ConstructionStoryboard({ stage, lifecycle }: ConstructionStoryboardProps) {
  const activeIndex = constructionStageIndex(stage);
  return <section
    className="cw-construction-storyboard"
    style={{
      display: "grid",
      gap: "12px",
      color: "var(--ae-text, #263A53)",
    }}
    aria-label="Construction storyboard"
  >
    <header style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
      <div>
        <p
          className="world-os-kicker"
          style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "10px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}
        >
          Stored work geometry
        </p>
        <h3 style={{ margin: "2px 0 0", fontSize: "14px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
          Construction storyboard
        </h3>
      </div>
      <span
        className="cw-pill cw-pill--accent"
        style={{
          padding: "2px 7px",
          borderRadius: "3px",
          fontFamily: "var(--ae-font-mono)",
          fontSize: "10px",
          fontWeight: 600,
          whiteSpace: "nowrap",
          background: activeIndex >= 0 ? "var(--ae-wash-accent, #EAF0FC)" : "var(--ae-surface-2, #E5ECE9)",
          color: activeIndex >= 0 ? "var(--ae-accent, #2457D6)" : "var(--ae-text-2, #4A5C6E)",
          border: `1px solid ${activeIndex >= 0 ? "var(--ae-accent, #2457D6)" : "var(--ae-border-soft, #C8D0D3)"}`,
        }}
      >
        {activeIndex < 0 ? `Lifecycle: ${lifecycle}` : `Current: ${CONSTRUCTION_STAGES[activeIndex].label}`}
      </span>
    </header>

    <div
      style={{
        display: "grid",
        gridTemplateColumns: "repeat(4, minmax(0, 1fr))",
        gap: "4px",
        padding: "8px",
        borderRadius: "3px",
        background: "var(--ae-surface-2, #E5ECE9)",
        border: "1px solid var(--ae-border-soft, #C8D0D3)",
      }}
      aria-hidden="true"
    >
      {CONSTRUCTION_STAGES.map((item, index) => {
        const state = activeIndex < 0 ? "future" : index < activeIndex ? "passed" : index === activeIndex ? "current" : "future";
        const barColor = state === "passed"
          ? "var(--ae-text-hi, #12233F)"
          : state === "current"
            ? "var(--ae-accent, #2457D6)"
            : "var(--ae-border-soft, #C8D0D3)";
        return <div key={item.key} style={{ height: "6px", borderRadius: "2px", background: barColor }} />;
      })}
    </div>

    <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: "8px" }}>
      {CONSTRUCTION_STAGES.map((item, index) => {
        const state = activeIndex < 0 ? "future" : index < activeIndex ? "passed" : index === activeIndex ? "current" : "future";
        const isCurrent = state === "current";
        const isPassed = state === "passed";
        return <article
          key={item.key}
          data-stage={item.key}
          style={{
            display: "grid",
            gap: "6px",
            minWidth: 0,
            padding: "8px",
            borderRadius: "4px",
            background: isCurrent
              ? "var(--ae-wash-accent, #EAF0FC)"
              : isPassed
                ? "var(--ae-surface-3, #F3F6F4)"
                : "var(--ae-surface-1, #FAFCFA)",
            border: `1px solid ${isCurrent ? "var(--ae-accent, #2457D6)" : "var(--ae-border-soft, #C8D0D3)"}`,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "4px" }}>
            <strong
              style={{
                fontFamily: "var(--ae-font-mono)",
                fontSize: "10px",
                fontWeight: 700,
                letterSpacing: "0.05em",
                textTransform: "uppercase",
                color: isCurrent ? "var(--ae-accent, #2457D6)" : "var(--ae-text-hi, #12233F)",
              }}
            >
              {item.label}
            </strong>
            <span
              aria-hidden="true"
              style={{
                width: "8px",
                height: "8px",
                borderRadius: "50%",
                background: isPassed
                  ? "var(--ae-pos-dot, #B7D64A)"
                  : isCurrent
                    ? "var(--ae-accent, #2457D6)"
                    : "var(--ae-surface-2, #E5ECE9)",
                border: `1.5px solid ${isPassed ? "var(--ae-pos, #6A8418)" : isCurrent ? "var(--ae-accent, #2457D6)" : "var(--ae-border, #8FA0AA)"}`,
              }}
            />
          </div>
          <div style={{ borderRadius: "3px", overflow: "hidden", border: "1px solid var(--ae-border-soft, #C8D0D3)", opacity: state === "future" ? 0.6 : 1 }}>
            <ConstructionStageArt stage={item.key} compact />
          </div>
          <small
            style={{
              fontFamily: "var(--ae-font-mono)",
              fontSize: "10px",
              color: isCurrent ? "var(--ae-accent, #2457D6)" : isPassed ? "var(--ae-text, #263A53)" : "var(--ae-text-3, #526476)",
            }}
          >
            {isPassed ? "Observed" : isCurrent ? "Current stage" : "Not reached"}
          </small>
        </article>;
      })}
    </div>
    <p style={{ margin: 0, fontSize: "11px", lineHeight: 1.45, color: "var(--ae-text-2, #4A5C6E)" }}>
      Stages are derived from committed work units. Unreached stages are reference geometry, not claimed progress.
    </p>
  </section>;
}
