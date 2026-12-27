import { AudioLines, ChevronDown, Menu } from "lucide-react";
import { useEffect, useState } from "react";
import { type Dashboard, type LogEvent, type Mode, type Status, modes, params } from "./api";
import { ThemeToggle } from "./components/ThemeToggle";
import { Evidence } from "./components/ui";
import { useRemote } from "./hooks/useRemote";
import { useTheme } from "./hooks/useTheme";
import { Assistant } from "./pages/Assistant";
import { EvaluationView } from "./pages/Evaluation";
import { Explorer } from "./pages/Explorer";
import { IncidentFeed, Investigation } from "./pages/Incidents";
import { Overview } from "./pages/Overview";
import { Sources } from "./pages/Sources";
import { type Page, currentRoute, navigation } from "./routes";

/** App shell: navigation, top bar, hash routing and the live update stream. */
export function App() {
  const [route, setRoute] = useState(currentRoute);
  const [mode, setMode] = useState<Mode>("all");
  const [minutes, setMinutes] = useState(15);
  const [revision, setRevision] = useState(0);
  const [statusRevision, setStatusRevision] = useState(0);
  const [connected, setConnected] = useState(false);
  const [mobile, setMobile] = useState(false);
  const [service, setService] = useState("");
  const [range, setRange] = useState<{ start: number; end?: number } | null>(null);
  const [evidence, setEvidence] = useState<LogEvent | null>(null);
  const [focusIncident, setFocusIncident] = useState<number | null>(null);
  const [seedQuestion, setSeedQuestion] = useState("");
  const status = useRemote<Status>("/status", statusRevision);
  const dashboard = useRemote<Dashboard>(route.page === "overview" ? "/dashboard" + params({ mode, minutes }) : "", revision);

  useEffect(() => {
    const hash = () => { setRoute(currentRoute()); setMobile(false); window.scrollTo(0, 0); };
    window.addEventListener("hashchange", hash);
    const stream = new EventSource("/api/updates");
    stream.onopen = () => setConnected(true);
    stream.onmessage = () => { setConnected(true); setRevision(value => value + 1); };
    stream.onerror = () => setConnected(false);
    const timer = window.setInterval(() => {
      setStatusRevision(value => value + 1);
      setRevision(value => value + 1);
    }, 12_000);
    return () => { stream.close(); window.clearInterval(timer); window.removeEventListener("hashchange", hash); };
  }, []);

  function go(page: Page, incident?: number) {
    setMobile(false);
    window.location.hash = page + (incident ? "/" + incident : "");
  }

  const openIncident = (incident: number) => go("incidents", incident);
  const refresh = () => { setRevision(value => value + 1); setStatusRevision(value => value + 1); };
  const openLogs = (value: string, filter: { start: number; end?: number } | null) => {
    setService(value); setRange(filter); go("logs");
  };
  const investigate = (incident: number) => {
    setFocusIncident(incident);
    setSeedQuestion("What happened and what should I check first?");
    go("assistant");
  };
  const { choice: themeChoice, setChoice: setThemeChoice } = useTheme();
  const active = navigation.find(item => item.page === route.page)!;

  return <div className="app-frame">
    {mobile && <button className="mobile-shade" aria-label="Close navigation" onClick={() => setMobile(false)} />}
    <aside className={`sidebar ${mobile ? "mobile-open" : ""}`}>
      <button className="brand" onClick={() => go("overview")}><span className="brand-icon"><AudioLines size={19} strokeWidth={2.4} /></span>
        <strong>SignalDeck</strong>
      </button>
      <nav aria-label="Workspace">
        {navigation.map(item => <button key={item.page} aria-current={route.page === item.page ? "page" : undefined}
          className={route.page === item.page ? "selected" : ""} onClick={() => {
            if (item.page === "logs") { setService(""); setRange(null); }
            go(item.page);
          }}><item.icon size={16} strokeWidth={1.8} />{item.label}</button>)}
      </nav>
      <div className="runtime"><i className={connected ? "connected" : ""} />
        <span>Local runtime</span><small>{connected ? "Connected" : "Connecting"}</small>
      </div>
    </aside>

    <div className="workspace">
      <header className="topbar">
        <div className="breadcrumbs"><button className="icon-button menu-button" aria-label="Open navigation" onClick={() => setMobile(true)}><Menu size={22} /></button>
          <span className="workspace-caption">Workspace</span><span aria-hidden="true">/</span><strong>{active.label}</strong></div>
        <div className="top-actions">
          <span className={`local-status ${status.data?.ollama.generation ? "ready" : ""}`}><i />{status.data?.ollama.generation ? "Local AI ready" : "Local AI offline"}</span>
          <label className="select-wrap mode-select"><select aria-label="Data mode" value={mode} onChange={event => {
            setMode(event.target.value as Mode); setRange(null); setService("");
          }}>{Object.entries(modes).map(([key, label]) => <option value={key} key={key}>{label}</option>)}</select><ChevronDown size={14} /></label>
          <ThemeToggle choice={themeChoice} change={setThemeChoice} />
        </div>
      </header>

      <main className="main-content">
        {status.data?.public_demo && <p className="demo-banner" role="note">
          <strong>Public demo.</strong> Demo traffic is already running. Run a failure scenario on the Overview page to watch an incident form.
          Visitors share this data, and it clears when the server restarts.
        </p>}
        {route.page === "overview" && <Overview data={dashboard.data} error={dashboard.error} minutes={minutes} setMinutes={setMinutes}
          status={status.data} refresh={refresh} changeMode={setMode} openLogs={openLogs}
          openIncident={openIncident} go={go} />}
        {route.page === "logs" && <Explorer key={`${mode}:${service}`} mode={mode} revision={revision} selectedService={service}
          range={range} clearRange={() => setRange(null)} />}
        {route.page === "incidents" && <IncidentFeed mode={mode} revision={revision} open={openIncident} selected={route.incident}>
          {route.incident !== null && <Investigation key={route.incident} incidentId={route.incident} revision={revision}
            adaptive={status.data?.live_detector === "adaptive"}
            back={() => go("incidents")} analyze={investigate} open={setEvidence} openIncident={openIncident} refresh={refresh} />}
        </IncidentFeed>}
        {route.page === "assistant" && <Assistant mode={mode} incident={focusIncident} seeded={seedQuestion}
          clearIncident={() => { setFocusIncident(null); setSeedQuestion(""); }} openIncident={openIncident} />}
        {route.page === "sources" && <Sources status={status.data} revision={revision} refresh={refresh} chooseMode={setMode}
          explore={() => go("logs")} />}
        {route.page === "evaluation" && <EvaluationView />}
      </main>
    </div>
    {evidence && <Evidence event={evidence} close={() => setEvidence(null)} />}
  </div>;
}
