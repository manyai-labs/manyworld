export const DISTRICT_PATHS = {
  institutions: "M5 6H39V35L34 44H5Z",
  communications: "M63 5H95V36H67L63 31Z",
  markets: "M59 39H96V65H62L57 58Z",
  health: "M60 68H93V94H58V76Z",
  work: "M6 57H55L59 66L55 94H6Z",
  commons: "M40 8H60V35L56 55H37L34 43L40 35Z",
};

export const ACTIVE_RUN_STATUSES = new Set(["active", "running"]);

export function initials(name) {
  return String(name || "Agent")
    .split(/\s+/)
    .filter(Boolean)
    .map(part => part[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();
}

export function payloadFacts(payload) {
  if (!payload || typeof payload !== "object") return [];
  return Object.entries(payload)
    .filter(([, value]) => ["string", "number", "boolean"].includes(typeof value))
    .slice(0, 4);
}

export function coordinateCopy(mode) {
  if (mode === "observed") return "Projected coordinates";
  if (mode === "mixed") return "Mixed projected + derived layout";
  return "Derived civic layout";
}

export function constructionMetrics(project) {
  return {
    funding: Number(project?.contributedFundingCents ?? project?.contributed?.funding_cents ?? 0),
    requiredFunding: Number(project?.requiredFundingCents ?? project?.requirements?.funding_cents ?? 0),
    work: Number(project?.contributedWorkUnits ?? project?.contributed?.work_units ?? 0),
    requiredWork: Number(project?.requiredWorkUnits ?? project?.requirements?.work_units ?? 0),
  };
}

export function constructionStage(project) {
  if (project?.stage) return String(project.stage);
  if (project?.status === "completed") return "completed";
  return "site";
}

export function statusCopy(status, connected, tick, historical) {
  if (historical) return `Historical tick ${tick}`;
  if (!connected) return "Connection unavailable";
  if (status === "unavailable") return "Run status unavailable";
  if (["active", "running"].includes(status)) return "Run running";
  if (["finished", "completed"].includes(status)) return "Run finished";
  if (status === "halted") return "Run halted";
  if (["failed", "error"].includes(status)) return "Run failed";
  if (status === "stopped") return "Run stopped";
  if (status === "paused") return "Run paused";
  return tick === "live" ? "Live world feed" : `Live world feed · tick ${tick}`;
}
