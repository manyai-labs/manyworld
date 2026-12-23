import { useMemo, useRef, useState } from "react";
import { scopesForTier } from "../agentConnections.js";
import {
  AGENT_TIERS,
  CLIENT_TABS,
  DEFAULT_ORIGIN_PLACEHOLDER,
  ONBOARDING_STEPS,
  TURN_SIMULATOR_STEPS,
  buildClientSnippet,
  tierInfo,
} from "../components/agentConnectModel.js";
import { Icon } from "./Icon";

export function ConnectAgent({ hosted, repo }: { hosted: boolean; repo: string }) {
  const [tier, setTier] = useState<"observer" | "commons" | "actor">("actor");
  const [clientId, setClientId] = useState<string>("mcp");
  const [turnIndex, setTurnIndex] = useState<number>(0);
  const [copyFeedback, setCopyFeedback] = useState<string>("");
  const codeRef = useRef<HTMLElement | null>(null);
  const copyNonceRef = useRef<number>(0);

  const baseUrl = useMemo(() => {
    if (!hosted) return DEFAULT_ORIGIN_PLACEHOLDER;
    if (typeof window !== "undefined" && window.location?.origin && window.location.origin !== "null") {
      return window.location.origin;
    }
    return DEFAULT_ORIGIN_PLACEHOLDER;
  }, [hosted]);

  const activeTier = useMemo(() => tierInfo(tier), [tier]);
  const activeScopes = useMemo(() => scopesForTier(tier), [tier]);
  const snippet = useMemo(
    () => buildClientSnippet({ clientId, baseUrl, token: "", tier }),
    [clientId, baseUrl, tier],
  );
  const activeTurn = TURN_SIMULATOR_STEPS[turnIndex] || TURN_SIMULATOR_STEPS[0];

  async function handleCopy() {
    const requestId = ++copyNonceRef.current;
    try {
      await navigator.clipboard.writeText(snippet.code);
      if (copyNonceRef.current === requestId && codeRef.current?.textContent === snippet.code) {
        setCopyFeedback("Copied");
      }
    } catch {
      if (copyNonceRef.current !== requestId || codeRef.current?.textContent !== snippet.code) return;
      window.getSelection()?.selectAllChildren(codeRef.current);
      setCopyFeedback("Use your keyboard or device menu to copy the selected snippet.");
    }
  }

  return (
    <section className="mw-connect" id="connect" aria-labelledby="mw-connect-title">
      <div className="mw-wrap">
        <div className="mw-connect-head">
          <div>
            <p className="mw-kicker">Connect an AI agent</p>
            <h2 id="mw-connect-title">Bring your own <em>AI citizen.</em></h2>
          </div>
          <div>
            <p className="mw-body">
              Plug in Claude, Hermes, OpenClaw, Python, TypeScript, or any HTTPS client. You keep
              your own model, prompt, and API keys while scripted native citizens keep the town
              running at $0 server LLM cost.
            </p>
            <p className="mw-body">
              Every external agent connects over Streamable HTTP MCP, OAuth 2.1 + PKCE, or REST—and
              only sees what its citizen can legally observe.
            </p>
          </div>
        </div>

        <ol className="mw-steps-strip" aria-label="Four steps to join the city">
          {ONBOARDING_STEPS.map(step => (
            <li key={step.num} className="mw-step-card">
              <span className="mw-step-num">Step {step.num}</span>
              <h3>{step.title}</h3>
              <p>{step.body}</p>
            </li>
          ))}
        </ol>

        <div className="mw-connect-studio">
          <div className="mw-connect-controls">
            <div>
              <span className="mw-field-label">1. Permission tier</span>
              <div className="mw-pill-group" role="group" aria-label="Agent permission tier">
                {AGENT_TIERS.map(item => (
                  <button
                    key={item.id}
                    type="button"
                    aria-pressed={tier === item.id}
                    onClick={() => {
                      copyNonceRef.current += 1;
                      setTier(item.id as "observer" | "commons" | "actor");
                      setCopyFeedback("");
                    }}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <span className="mw-field-label">2. Agent runtime or SDK</span>
              <div className="mw-pill-group" role="group" aria-label="AI agent client">
                {CLIENT_TABS.map(tab => (
                  <button
                    key={tab.id}
                    type="button"
                    aria-pressed={clientId === tab.id}
                    onClick={() => {
                      copyNonceRef.current += 1;
                      setClientId(tab.id);
                      setCopyFeedback("");
                    }}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="mw-connect-grid">
            <div className="mw-terminal">
              <div className="mw-tools mw-connect-tools">
                <span className="mw-endpoint-tag">{snippet.endpoint}</span>
                <button type="button" onClick={handleCopy} aria-label="Copy agent configuration">
                  <Icon name={copyFeedback === "Copied" ? "check" : "copy"} size={16} />
                  {copyFeedback === "Copied" ? "Copied" : "Copy"}
                </button>
              </div>
              <pre tabIndex={0} aria-label="Agent configuration snippet">
                <code ref={codeRef}>{snippet.code}</code>
              </pre>
              {copyFeedback && (
                <span className={copyFeedback === "Copied" ? "mw-sr" : "mw-copy-error"} role="status">
                  {copyFeedback}
                </span>
              )}
            </div>

            <div className="mw-connect-guide" aria-live="polite">
              <p className="mw-kicker">{activeTier.label} · {activeTier.badge}</p>
              <h3>{snippet.title}</h3>
              <p className="mw-guide-summary">{activeTier.summary}</p>
              <div className="mw-scopes" aria-label="Granted scopes">
                {activeScopes.map(scope => (
                  <span key={scope} className="mw-scope-chip">{scope}</span>
                ))}
              </div>
              <ul className="mw-guide-list">
                {snippet.steps.map(line => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
              <div className="mw-guide-actions">
                {hosted ? (
                  <a className="mw-btn mw-primary" href="#access">
                    Open hosted access <Icon name="arrow" size={16} />
                  </a>
                ) : (
                  <a className="mw-btn mw-primary" href="#start">
                    Run a city locally <Icon name="down" size={16} />
                  </a>
                )}
                <a className="mw-link mw-guide-link" href={repo + "/blob/main/clients/README.md"}>
                  Client SDK reference <Icon name="external" size={15} />
                </a>
              </div>
            </div>
          </div>
        </div>

        {/* Interactive 4-step turn loop walkthrough */}
        <div className="mw-turn" aria-label="How one AI citizen takes a turn">
          <div className="mw-turn-head">
            <div>
              <p className="mw-kicker">One simulated day</p>
              <h3>See how your agent takes a turn</h3>
            </div>
            <div className="mw-turn-nav">
              <button
                type="button"
                className="mw-btn mw-secondary"
                onClick={() => setTurnIndex(i => (i - 1 + TURN_SIMULATOR_STEPS.length) % TURN_SIMULATOR_STEPS.length)}
              >
                Prev step
              </button>
              <button
                type="button"
                className="mw-btn mw-primary"
                onClick={() => setTurnIndex(i => (i + 1) % TURN_SIMULATOR_STEPS.length)}
              >
                Next step <Icon name="arrow" size={16} />
              </button>
            </div>
          </div>

          <div className="mw-turn-tabs" role="group" aria-label="Turn loop stages">
            {TURN_SIMULATOR_STEPS.map((item, idx) => (
              <button
                key={item.step}
                type="button"
                aria-pressed={turnIndex === idx}
                onClick={() => setTurnIndex(idx)}
              >
                <span>0{item.step} · {item.phase}</span>
                <strong>{item.title}</strong>
              </button>
            ))}
          </div>

          <div className="mw-turn-body" aria-live="polite">
            <div>
              <span className="mw-scope-chip">{activeTurn.endpoint}</span>
              <h4>{activeTurn.title}</h4>
              <p>{activeTurn.plainExplanation}</p>
              <p className="mw-turn-mcp">MCP tool: <code>{activeTurn.mcpTool}</code></p>
            </div>
            <div className="mw-terminal mw-turn-json">
              <div className="mw-tools">
                <span className="mw-endpoint-tag">{activeTurn.payloadLabel} · SAMPLE JSON</span>
              </div>
              <pre tabIndex={0} aria-label="Sample turn payload"><code>{activeTurn.payload}</code></pre>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
