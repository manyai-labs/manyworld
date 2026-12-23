import { useEffect, useMemo, useRef, useState } from "react";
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
  const tierLocked = Boolean(token);
  const [selectedTier, setSelectedTier] = useState<"observer" | "commons" | "actor">(defaultTier);
  const [clientId, setClientId] = useState<string>("mcp");
  const [copyState, setCopyState] = useState<{ ok: boolean; message: string } | null>(null);
  const codeRef = useRef<HTMLElement | null>(null);
  const copyNonceRef = useRef<number>(0);
  const timerRef = useRef<number | null>(null);

  const tier = tierLocked ? defaultTier : selectedTier;

  const clearCopyFeedback = () => {
    copyNonceRef.current += 1;
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    setCopyState(null);
  };

  useEffect(() => () => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
    }
  }, []);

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
    const requestId = ++copyNonceRef.current;
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    try {
      await navigator.clipboard.writeText(snippet.code);
      if (copyNonceRef.current !== requestId) return;
      setCopyState({ ok: true, message: `Copied ${snippet.title} snippet.` });
      timerRef.current = window.setTimeout(() => {
        if (copyNonceRef.current === requestId) {
          setCopyState(null);
          timerRef.current = null;
        }
      }, 2500);
    } catch {
      if (copyNonceRef.current !== requestId) return;
      if (codeRef.current) {
        window.getSelection()?.selectAllChildren(codeRef.current);
      }
      setCopyState({
        ok: false,
        message: "Clipboard access failed. The snippet is selected for manual copy.",
      });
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
            <span className="ae-connect-studio__label">
              {tierLocked ? "1. Credential permission tier (locked)" : "1. Citizen permission tier"}
            </span>
            {tierLocked ? (
              <div className="ae-connect-studio__group">
                <span className="ae-connect-studio__scope">
                  {activeTier.label} · {activeTier.badge}
                </span>
              </div>
            ) : (
              <div className="ae-connect-studio__group" role="group" aria-label="Agent permission tier">
                {AGENT_TIERS.map(item => (
                  <button
                    key={item.id}
                    type="button"
                    className="ae-connect-studio__btn"
                    aria-pressed={tier === item.id}
                    onClick={() => {
                      setSelectedTier(item.id as "observer" | "commons" | "actor");
                      clearCopyFeedback();
                    }}
                  >
                    {item.label} · {item.badge}
                  </button>
                ))}
              </div>
            )}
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
                    clearCopyFeedback();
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
              {copyState?.ok ? "Copied" : "Copy snippet"}
            </button>
          </div>
          <pre tabIndex={0} aria-label="Agent setup snippet"><code ref={codeRef}>{snippet.code}</code></pre>
          {copyState && (
            <div className="ae-connect-studio__copy-msg" role="status" aria-live="polite">
              {copyState.message}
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
