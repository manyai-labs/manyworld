import { useRef } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import {
  filterOrganizations,
  normalizeOrganizationsWorkspace,
} from "./organizationsWorkspaceModel.js";
import {
  validatedSelectedId,
  WorkspaceHeader,
  WorkspaceState,
  WorkspaceTable,
  workspaceUrl,
  useWorkspaceProjection,
} from "./workspaceShared";
import {
  organizationIdentity,
  organizationWorkspaceUrl,
  validatedOrganizationType,
} from "./workspaceRouteState.js";

type Organization = {
  id: number; name?: string; type?: string; status?: string; active?: boolean;
  sector?: string; region_id?: number; region_name?: string; currency_code?: string;
  employees?: number; balance_cents?: number; reserve_cents?: number; equity_cents?: number;
  founded_tick?: number; listed_tick?: number; bankrupt_tick?: number; mandate?: string;
  capacity?: number;
};
type OrganizationProjection = {
  organizations?: Organization[];
  firms?: Organization[];
  banks?: Organization[];
  institutions?: { legal_enabled?: boolean; politics_enabled?: boolean; agencies?: Organization[] };
  contracts?: Array<Record<string, unknown>>;
  disclosures?: Array<Record<string, unknown>>;
};

function label(value: unknown, fallback = "—") {
  if (value === null || value === undefined || value === "") return fallback;
  return String(value).replaceAll("_", " ");
}

function money(cents: unknown, currency: unknown) {
  if (!Number.isFinite(cents)) return "—";
  return `${(Number(cents) / 100).toFixed(2)} ${label(currency, "currency not exposed")}`;
}

function statusPillStyle(status: unknown) {
  const s = String(status || "").toLowerCase();
  if (["listed", "active", "open", "executed"].includes(s)) {
    return { background: "var(--ae-wash-pos, #EDF5D1)", color: "var(--ae-ink-pos, #12233F)", borderColor: "var(--ae-pos, #6A8418)" };
  }
  if (["bankrupt", "failed", "closed", "cancelled", "rejected"].includes(s)) {
    return { background: "var(--ae-wash-neg, #FCECE9)", color: "var(--ae-ink-neg, #8F1F12)", borderColor: "var(--ae-neg, #E44732)" };
  }
  if (["pending", "under_review", "paused"].includes(s)) {
    return { background: "var(--ae-wash-caution, #FDF4E1)", color: "var(--ae-ink-caution, #6E3F04)", borderColor: "var(--ae-caution, #B4690E)" };
  }
  return { background: "var(--ae-surface-2, #E5ECE9)", color: "var(--ae-text-2, #4A5C6E)", borderColor: "var(--ae-border-soft, #C8D0D3)" };
}

function StatusPill({ value }: { value: unknown }) {
  const tone = statusPillStyle(value);
  return <span
    className="cw-pill"
    style={{
      display: "inline-flex",
      alignItems: "center",
      padding: "2px 7px",
      borderRadius: "3px",
      borderWidth: "1px",
      borderStyle: "solid",
      borderColor: tone.borderColor,
      background: tone.background,
      color: tone.color,
      fontFamily: "var(--ae-font-mono)",
      fontSize: "10px",
      fontWeight: 600,
      letterSpacing: "0.05em",
      textTransform: "uppercase",
      whiteSpace: "nowrap",
    }}
  >{label(value)}</span>;
}

const CONTROL_STYLE = {
  minHeight: "36px",
  padding: "4px 10px",
  borderRadius: "3px",
  border: "1px solid var(--ae-border, #8FA0AA)",
  background: "var(--ae-surface-1, #FAFCFA)",
  color: "var(--ae-text-hi, #12233F)",
  fontSize: "12px",
} as const;

export function OrganizationsWorkspace() {
  const projection = useWorkspaceProjection<OrganizationProjection>("workspace.organizations", "/api/v2/workspaces/organizations");
  const { organizationType, organizationId } = useParams();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const searchRevision = searchParams.toString();
  const pendingSearchParams = useRef(searchRevision);
  if (pendingSearchParams.current !== searchRevision) {
    pendingSearchParams.current = searchRevision;
  }
  const model = normalizeOrganizationsWorkspace(projection.data || {});
  const filters = {
    q: searchParams.get("q") || "",
    type: searchParams.get("type") || "",
    sector: searchParams.get("sector") || "",
    region: searchParams.get("region") || "",
    status: searchParams.get("status") || "",
    activeOnly: searchParams.get("active") === "1",
  };
  const filtered = filterOrganizations(model.organizations, filters) as Organization[];
  const selectedId = validatedSelectedId(organizationId);
  const selectedType = validatedOrganizationType(organizationType);
  const selectedCandidates = selectedId === null
    ? []
    : model.organizations.filter(item => Number(item.id) === selectedId) as Organization[];
  const selected = selectedType
    ? selectedCandidates.find(item => validatedOrganizationType(item.type) === selectedType)
    : selectedCandidates.length === 1 ? selectedCandidates[0] : undefined;
  const selectedIdentity = selected ? organizationIdentity(selected.type, selected.id) : null;
  const ambiguousLegacyId = selectedId !== null && selectedType === null && selectedCandidates.length > 1;
  const disclosures = selected?.type === "firm"
    ? model.disclosures.filter(item => Number(item.firm_id) === Number(selected.id))
    : [];
  const unique = (key: keyof Organization) => [...new Set(model.organizations.map(item => item[key]).filter(Boolean).map(String))].sort();
  const patchFilter = (key: string, value: string | boolean) => {
    const next = new URLSearchParams(pendingSearchParams.current);
    if (value === "" || value === false) next.delete(key);
    else next.set(key, value === true ? "1" : String(value));
    pendingSearchParams.current = next.toString();
    setSearchParams(next, { replace: key === "q" });
  };
  const detailUrl = (organization: Organization) => {
    const base = organizationWorkspaceUrl(
      projection.runId,
      organization.type,
      organization.id,
      projection.observerState,
    ) || workspaceUrl(projection.runId, "organizations", projection.observerState);
    const url = new URL(base, "http://civic-atlas.local");
    for (const [key, value] of [
      ["q", filters.q], ["type", filters.type], ["sector", filters.sector],
      ["region", filters.region], ["status", filters.status],
    ] as const) {
      if (value) url.searchParams.set(key, value);
    }
    if (filters.activeOnly) url.searchParams.set("active", "1");
    return `${url.pathname}${url.search}`;
  };

  return <section
    className="world-os-organizations-workspace"
    style={{ display: "grid", gap: "12px", color: "var(--ae-text, #263A53)" }}
  >
    <WorkspaceHeader title="Organizations" kicker="Authorized organization directory"
      sourceLabel="Organizations workspace committed projection" envelope={projection.envelope} />
    <WorkspaceState loading={projection.loading} error={projection.error}>
      <dl
        className="cw-kpi-strip"
        aria-label="Organization summary"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))",
          gap: "1px",
          margin: 0,
          background: "var(--ae-border-soft, #C8D0D3)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "8px",
          overflow: "hidden",
        }}
      >
        {[
          ["Organizations", model.organizations.length, false],
          ["Active", model.organizations.filter(item => item.active === true).length, true],
          ["Firms", model.firms.length, false],
          ["Banks", model.banks.length, false],
          ["Agencies", model.agencies.length, false],
        ].map(([term, val, accent]) => (
          <div key={String(term)} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", padding: "9px 14px", background: "var(--ae-surface-2, #E5ECE9)" }}>
            <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>{term}</dt>
            <dd style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "14px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: accent ? "var(--ae-accent, #2457D6)" : "var(--ae-text-hi, #12233F)" }}>{val}</dd>
          </div>
        ))}
      </dl>

      {(!model.institutions.legalEnabled || !model.institutions.politicsEnabled) && (
        <div className="world-os-institution-state" aria-label="Institution configuration" style={{ display: "flex", flexWrap: "wrap", gap: "8px" }}>
          {!model.institutions.legalEnabled && (
            <p
              className="world-os-disabled-callout"
              style={{
                margin: 0,
                padding: "8px 12px",
                borderRadius: "4px",
                border: "1px solid var(--ae-caution, #B4690E)",
                background: "var(--ae-wash-caution, #FDF4E1)",
                color: "var(--ae-ink-caution, #6E3F04)",
                fontSize: "12px",
              }}
            >
              Legal institutions are disabled for this run.
            </p>
          )}
          {!model.institutions.politicsEnabled && (
            <p
              className="world-os-disabled-callout"
              style={{
                margin: 0,
                padding: "8px 12px",
                borderRadius: "4px",
                border: "1px solid var(--ae-caution, #B4690E)",
                background: "var(--ae-wash-caution, #FDF4E1)",
                color: "var(--ae-ink-caution, #6E3F04)",
                fontSize: "12px",
              }}
            >
              Political institutions are disabled for this run.
            </p>
          )}
        </div>
      )}

      <div
        className="cw-toolbar world-os-filters"
        aria-label="Organization filters"
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "flex-end",
          gap: "10px",
          padding: "10px 14px",
          background: "var(--ae-surface-1, #FAFCFA)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "8px",
        }}
      >
        <label style={{ display: "grid", gap: "4px", fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--ae-text-2, #4A5C6E)" }}>
          Search <input type="search" value={filters.q} onChange={event => patchFilter("q", event.target.value)} style={CONTROL_STYLE} />
        </label>
        <label style={{ display: "grid", gap: "4px", fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--ae-text-2, #4A5C6E)" }}>
          Type <select value={filters.type} onChange={event => patchFilter("type", event.target.value)} style={CONTROL_STYLE}><option value="">All</option>{unique("type").map(value => <option key={value}>{value}</option>)}</select>
        </label>
        <label style={{ display: "grid", gap: "4px", fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--ae-text-2, #4A5C6E)" }}>
          Sector <select value={filters.sector} onChange={event => patchFilter("sector", event.target.value)} style={CONTROL_STYLE}><option value="">All</option>{unique("sector").map(value => <option key={value}>{value}</option>)}</select>
        </label>
        <label style={{ display: "grid", gap: "4px", fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--ae-text-2, #4A5C6E)" }}>
          Region <select value={filters.region} onChange={event => patchFilter("region", event.target.value)} style={CONTROL_STYLE}><option value="">All</option>{unique("region_name").map(value => <option key={value}>{value}</option>)}</select>
        </label>
        <label style={{ display: "grid", gap: "4px", fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--ae-text-2, #4A5C6E)" }}>
          Status <select value={filters.status} onChange={event => patchFilter("status", event.target.value)} style={CONTROL_STYLE}><option value="">All</option>{unique("status").map(value => <option key={value}>{value}</option>)}</select>
        </label>
        <label style={{ display: "inline-flex", alignItems: "center", gap: "6px", minHeight: "36px", fontSize: "12px", fontWeight: 600, color: "var(--ae-text-hi, #12233F)", cursor: "pointer" }}>
          <input type="checkbox" checked={filters.activeOnly} onChange={event => patchFilter("active", event.target.checked)} /> Active only
        </label>
      </div>

      <div className="world-os-organization-grid">
        <article
          className="cw-card world-os-workspace-card"
          style={{
            padding: 0,
            background: "var(--ae-surface-1, #FAFCFA)",
            border: "1px solid var(--ae-border-soft, #C8D0D3)",
            borderRadius: "8px",
            overflow: "hidden",
          }}
        >
          <header style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "10px 14px", margin: 0, background: "var(--ae-surface-2, #E5ECE9)", borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)" }}>
            <div>
              <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Directory</p>
              <h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>{filtered.length} matching organizations</h3>
            </div>
          </header>
          <div style={{ padding: "10px 12px" }}>
            <WorkspaceTable caption="Organization directory" rows={filtered} selectedId={selectedIdentity}
              rowKey={organization => organizationIdentity(organization.type, organization.id) || `unknown:${organization.id}`}
              onSelect={organization => navigate(detailUrl(organization))}
              columns={[
                { key: "name", label: "Organization", render: row => <Link to={detailUrl(row)} style={{ fontWeight: 600, color: "var(--ae-accent, #2457D6)" }}>{label(row.name, `Organization ${row.id}`)}</Link> },
                { key: "type", label: "Type", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)" }}>{label(row.type)}</span> },
                { key: "sector", label: "Sector / mandate", render: row => label(row.sector || row.mandate) },
                { key: "region", label: "Region", render: row => label(row.region_name, row.region_id == null ? "—" : `Region ${row.region_id}`) },
                { key: "status", label: "Status", render: row => <StatusPill value={row.status} /> },
                { key: "employees", label: "Employment", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontVariantNumeric: "tabular-nums" }}>{label(row.employees)}</span> },
              ]} />
          </div>
        </article>

        <aside
          className="cw-card world-os-workspace-card world-os-organization-detail"
          aria-live="polite"
          style={{
            padding: 0,
            background: "var(--ae-surface-1, #FAFCFA)",
            border: "1px solid var(--ae-border-soft, #C8D0D3)",
            borderRadius: "8px",
            overflow: "hidden",
          }}
        >
          <header style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "10px 14px", margin: 0, background: "var(--ae-surface-2, #E5ECE9)", borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)" }}>
            <div>
              <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Authoritative detail</p>
              <h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>{selected ? label(selected.name) : selectedId ? "Organization unavailable" : "Select an organization"}</h3>
            </div>
            {selected && <StatusPill value={selected.status} />}
          </header>
          <div style={{ padding: "12px 14px" }}>
            {selected ? <>
              <dl style={{ margin: 0 }}>
                <div><dt>Type</dt><dd style={{ color: "var(--ae-text-hi, #12233F)" }}>{label(selected.type)}</dd></div>
                <div><dt>Status</dt><dd style={{ color: "var(--ae-text-hi, #12233F)" }}>{label(selected.status)}</dd></div>
                <div><dt>Region</dt><dd style={{ color: "var(--ae-text-hi, #12233F)" }}>{label(selected.region_name)}</dd></div>
                <div><dt>Sector</dt><dd style={{ color: "var(--ae-text-hi, #12233F)" }}>{label(selected.sector)}</dd></div>
                <div><dt>Employment</dt><dd style={{ fontFamily: "var(--ae-font-mono)", color: "var(--ae-text-hi, #12233F)" }}>{label(selected.employees)}</dd></div>
                <div><dt>Public balance</dt><dd style={{ fontFamily: "var(--ae-font-mono)", fontWeight: 600, color: "var(--ae-text-hi, #12233F)" }}>{money(selected.balance_cents, selected.currency_code)}</dd></div>
                <div><dt>Reserves</dt><dd style={{ fontFamily: "var(--ae-font-mono)", color: "var(--ae-text-hi, #12233F)" }}>{money(selected.reserve_cents, selected.currency_code)}</dd></div>
                <div><dt>Equity</dt><dd style={{ fontFamily: "var(--ae-font-mono)", color: "var(--ae-text-hi, #12233F)" }}>{money(selected.equity_cents, selected.currency_code)}</dd></div>
                <div><dt>Founded</dt><dd style={{ fontFamily: "var(--ae-font-mono)", color: "var(--ae-text-2, #4A5C6E)" }}>{selected.founded_tick == null ? "—" : `Tick ${selected.founded_tick}`}</dd></div>
                <div><dt>Terminal tick</dt><dd style={{ fontFamily: "var(--ae-font-mono)", color: "var(--ae-text-2, #4A5C6E)" }}>{selected.bankrupt_tick == null ? "—" : `Tick ${selected.bankrupt_tick}`}</dd></div>
              </dl>
              {disclosures.length > 0 && (
                <section style={{ marginTop: "12px", paddingTop: "10px", borderTop: "1px solid var(--ae-border-soft, #C8D0D3)" }}>
                  <h4 style={{ margin: "0 0 6px", color: "var(--ae-text-hi, #12233F)" }}>Public disclosures</h4>
                  <ul>{disclosures.map(item => <li key={String(item.id)}>Tick {label(item.tick)} · {label(item.disclosure_type)}</li>)}</ul>
                </section>
              )}
            </> : <p style={{ margin: 0, color: "var(--ae-text-2, #4A5C6E)", fontSize: "12px", lineHeight: 1.5 }}>{ambiguousLegacyId
              ? "This legacy ID matches multiple organization types. Choose a typed directory row."
              : selectedId ? "The requested organization is not present in this authorized projection." : "Choose a validated directory row to inspect public fields."}</p>}
          </div>
        </aside>
      </div>

      {model.contracts.length > 0 && <article
        className="cw-card world-os-workspace-card world-os-organization-contracts"
        style={{
          padding: 0,
          margin: 0,
          background: "var(--ae-surface-1, #FAFCFA)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "8px",
          overflow: "hidden",
        }}
      >
        <header style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "10px 14px", margin: 0, background: "var(--ae-surface-2, #E5ECE9)", borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)" }}>
          <div>
            <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Public contract registry</p>
            <h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Contracts</h3>
          </div>
        </header>
        <div style={{ padding: "10px 12px" }}>
          <WorkspaceTable caption="Public contracts" rows={model.contracts}
            columns={[
              { key: "title", label: "Contract", render: row => label(row.title, `Contract ${row.id}`) },
              { key: "type", label: "Type", render: row => label(row.contract_type) },
              { key: "jurisdiction", label: "Jurisdiction", render: row => label(row.jurisdiction) },
              { key: "status", label: "Status", render: row => <StatusPill value={row.status} /> },
              { key: "tick", label: "Offered", render: row => row.offered_tick == null ? "—" : `Tick ${row.offered_tick}` },
            ]} />
        </div>
      </article>}
    </WorkspaceState>
  </section>;
}
