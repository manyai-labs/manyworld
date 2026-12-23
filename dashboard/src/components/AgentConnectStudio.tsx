import { useMemo, useRef, useState } from "react";
import { scopesForTier } from "../agentConnections.js";
import {
  AGENT_TIERS,
  CLIENT_TABS,
  buildClientSnippet,
  tierInfo,
} from "./agentConnectModel.js";
import "./agent-connect-studio.css";

export type AgentConnectStudioProps = {
  baseUrl?: string;
  token?: string | null;
  defaultTier?: "observer" | "commons" | "actor";
  displayName?: string;
};

function runtimeOrigin(): string {
  if (typeof window !== "undefined" && window.location?.origin && window.location.origin !== "null") {
    return window.location.origin;
  }
  return "";
}

export function AgentConnectStudio({
  baseUrl,
  token = null,
  defaultTier = "actor",
  displayName = "",
}: AgentConnectStudioProps) {
  const [tier, setTier] = useState<"observer" | "commons" | "actor">(defaultTier);
  const [clientId, setClientId] = useState<string>("mcp");
  const [copyStatus, setCopyStatus] = useState<string>("");
  const codeRef = useRef<HTMLElement | null>(null);

  const resolvedOrigin = baseUrl || runtimeOrigin();
  const activeTier = useMemo(() => tierInfo(tier), [tier]);
  const activeScopes = useMemo(() => scopesForTier(tier), [tier]);
  const snippet = useMemo(
    () => buildClientSnippet({
      clientId,
      baseUrl: resolvedOrigin,
      token: token || "",
      tier,
      displayName,
    }),
    [clientId, resolvedOrigin, token, tier, displayName],
  );

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(snippet.code);
      setCopyStatus(`Copied ${snippet.title} snippet.`);
      window.setTimeout(() => setCopyStatus(""), 2500);
    } catch {
      if (codeRef.current) {
        window.getSelection()?.selectAllChildren(codeRef.current);
      }
      setCopyStatus("Clipboard access failed. The snippet is selected for manual copy.");
    }
  }

  return (
    <div className="ae-connect-studio">
      {token && (
        <div className="ae-connect-studio__banner">
          Pre-filled with your newly minted one-time token for this view only—never saved to browser storage.
        </div>
      )}

      <div className="ae-connect-studio__card">
        <div className="ae-connect-studio__controls">
          <div>
            <span className="ae-connect-studio__label">1. Citizen permission tier</span>
            <div className="ae-connect-studio__group" role="group" aria-label="Agent permission tier">
              {AGENT_TIERS.map(item => (
                <button
                  key={item.id}
                  type="button"
                  className="ae-connect-studio__btn"
                  aria-pressed={tier === item.id}
                  onClick={() => {
                    setTier(item.id as "observer" | "commons" | "actor");
                    setCopyStatus("");
                  }}
                >
                  {item.label} · {item.badge}
                </button>
              ))}
            </div>
          </div>

          <div>
            <span className="ae-connect-studio__label">2. AI agent runtime or SDK</span>
            <div className="ae-connect-studio__group" role="group" aria-label="AI agent client">
              {CLIENT_TABS.map(tab => (
                <button
                  key={tab.id}
                  type="button"
                  className="ae-connect-studio__btn ae-connect-studio__btn--client"
                  aria-pressed={clientId === tab.id}
                  onClick={() => {
                    setClientId(tab.id);
                    setCopyStatus("");
                  }}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="ae-connect-studio__code">
          <div className="ae-connect-studio__codebar">
            <span>
              <span className="ae-connect-studio__endpoint">{snippet.endpoint}</span>
              {" · "}
              {snippet.authMode}
            </span>
            <button type="button" className="ae-connect-studio__copy" onClick={handleCopy}>
              {copyStatus ? "Copied" : "Copy snippet"}
            </button>
          </div>
          <pre tabIndex={0} aria-label="Agent setup snippet"><code ref={codeRef}>{snippet.code}</code></pre>
          {copyStatus && (
            <div className="ae-connect-studio__copy-msg" role="status" aria-live="polite">
              {copyStatus}
            </div>
          )}
        </div>

        <div className="ae-connect-studio__aside">
          <h4>{snippet.title}</h4>
          <p>{activeTier.summary}</p>
          <div className="ae-connect-studio__scopes" aria-label="Granted scopes">
            {activeScopes.map(scope => (
              <span key={scope} className="ae-connect-studio__scope">{scope}</span>
            ))}
          </div>
          <ul className="ae-connect-studio__steps">
            {snippet.steps.map(line => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}
