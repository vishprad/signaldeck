import {
  Activity, AlarmClock, ArrowLeft, ArrowRight, AudioLines, Bolt, ChartNoAxesCombined,
  ChevronDown, CircleAlert, CirclePlay, FlaskConical, Layers3,
  ListFilter, Logs, Menu, Radio, Search, Server, Sparkles, Square, Terminal, Waypoints,
} from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import {
  type Dashboard, type Incident, type LogEvent, type Mode, type Status, api, dateTime, modes, number, params, percent,
} from "./api";
import { SignalChart } from "./SignalChart";
import { Empty, ErrorLine, Evidence, IncidentList, Loading, LogTable } from "./ui";
import { Assistant, EvaluationView, Investigation, Sources } from "./views";

type Page = "overview" | "logs" | "incidents" | "assistant" | "sources" | "evaluation";
const navigation = [
  { page: "overview", label: "Overview", icon: ChartNoAxesCombined },
  { page: "logs", label: "Log explorer", icon: Logs },
  { page: "incidents", label: "Incidents", icon: Waypoints },
  { page: "assistant", label: "Assistant", icon: Sparkles },
  { page: "sources", label: "Sources", icon: Layers3 },
  { page: "evaluation", label: "Evaluation", icon: FlaskConical },
] as const;

function currentRoute() {
  const [name, identifier] = window.location.hash.replace("#", "").split("/");
  const page = navigation.some(item => item.page === name) ? name as Page : "overview";
  const incident = page === "incidents" && /^\d+$/.test(identifier ?? "") ? Number(identifier) : null;
  return { page, incident };
}

export function useRemote<T>(path: string, revision = 0) {
  const [store, setStore] = useState<{ path: string; result: T } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!path) return;
    let active = true;
    const controller = new AbortController();
    api<T>(path, undefined, "GET", controller.signal).then(result => {
      if (active) { setStore({ path, result }); setError(""); }
    }).catch(cause => { if (active) setError(cause.message); });
    return () => { active = false; controller.abort(); };
  }, [path, revision]);
  return { data: store?.path === path ? store.result : null, error };
}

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
  const active = navigation.find(item => item.page === route.page)!;

  return <div className="app-frame">
    {mobile && <button className="mobile-shade" aria-label="Close navigation" onClick={() => setMobile(false)} />}
    <aside className={`sidebar ${mobile ? "mobile-open" : ""}`}>
      <button className="brand" onClick={() => go("overview")}><span className="brand-icon"><AudioLines size={22} strokeWidth={2.4} /></span>
        <span><strong>SignalDeck</strong><small>Local log intelligence</small></span>
      </button>
      <nav aria-label="Workspace">
        <span className="nav-label">Workspace</span>
        {navigation.slice(0, 4).map(item => <button key={item.page} aria-current={route.page === item.page ? "page" : undefined}
          className={route.page === item.page ? "selected" : ""} onClick={() => {
            if (item.page === "logs") { setService(""); setRange(null); }
            go(item.page);
          }}><item.icon size={18} />{item.label}</button>)}
        <span className="nav-label second-label">Operations</span>
        {navigation.slice(4).map(item => <button key={item.page} aria-current={route.page === item.page ? "page" : undefined}
          className={route.page === item.page ? "selected" : ""} onClick={() => go(item.page)}><item.icon size={18} />{item.label}</button>)}
      </nav>
      <div className="runtime"><span className="runtime-icon"><Terminal size={17} /></span><span><strong>Local runtime</strong>
        <small><i className={connected ? "connected" : ""} />{connected ? "Connected" : "Connecting"}</small></span></div>
    </aside>

    <div className="workspace">
      <header className="topbar">
        <div className="breadcrumbs"><button className="icon-button menu-button" aria-label="Open navigation" onClick={() => setMobile(true)}><Menu size={22} /></button>
          <span>Workspace</span><span aria-hidden="true">/</span><strong>{active.label}</strong></div>
        <div className="top-actions">
          <span className={`local-status ${status.data?.ollama.generation ? "ready" : ""}`}><i />{status.data?.ollama.generation ? "Local AI ready" : "Local AI offline"}</span>
          <label className="select-wrap mode-select"><Radio size={15} /><select aria-label="Data mode" value={mode} onChange={event => {
            setMode(event.target.value as Mode); setRange(null); setService("");
          }}>{Object.entries(modes).map(([key, label]) => <option value={key} key={key}>{label}</option>)}</select><ChevronDown size={14} /></label>
        </div>
      </header>

      <main className="main-content">
        {route.page === "overview" && <Overview data={dashboard.data} error={dashboard.error} minutes={minutes} setMinutes={setMinutes}
          status={status.data} mode={mode} refresh={refresh} changeMode={setMode} openLogs={openLogs}
          openIncident={openIncident} go={go} />}
        {route.page === "logs" && <Explorer key={mode} mode={mode} revision={revision} selectedService={service}
          range={range} clearRange={() => setRange(null)} open={setEvidence} />}
        {route.page === "incidents" && (route.incident
          ? <Investigation key={route.incident} incidentId={route.incident} revision={revision}
            back={() => go("incidents")} analyze={investigate} open={setEvidence} openIncident={openIncident} refresh={refresh} />
          : <IncidentFeed mode={mode} revision={revision} open={openIncident} />)}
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

export function PageTitle({ title, text }: { title: string; text: string }) {
  return <div className="page-title"><h1>{title}</h1><p>{text}</p></div>;
}

function Overview({ data, error, minutes, setMinutes, status, mode, refresh, changeMode, openLogs, openIncident, go }: {
  data: Dashboard | null; error: string; minutes: number; setMinutes: (n: number) => void; status: Status | null;
  mode: Mode; refresh: () => void; changeMode: (mode: Mode) => void;
  openLogs: (service: string, range: { start: number; end?: number } | null) => void;
  openIncident: (id: number) => void; go: (page: Page) => void;
}) {
  const stats = [
    { label: "Log volume", value: data && number(data.events), hint: data ? `${number(data.ingested_per_minute)} ingested in the last minute` : "Current time window", icon: Logs, tint: "green" },
    { label: "Error rate", value: data && percent(data.events ? data.errors / data.events : 0), hint: data ? `${number(data.errors)} error-level events` : "ERROR and CRITICAL", icon: CircleAlert, tint: "orange" },
    { label: "Anomalies", value: data && number(data.anomalies), hint: "From the live service baseline", icon: Activity, tint: "violet" },
    { label: "Active incidents", value: data && number(data.open_incidents), hint: "Open or under investigation", icon: Waypoints, tint: "blue" },
  ];
  return <>
    <div className="page-heading">
      <PageTitle title="Operations overview" text="Monitor log activity, spot anomalies, and investigate correlated incidents." />
      <label className="select-wrap window-select"><AlarmClock size={16} /><select aria-label="Time window" value={minutes} onChange={event => setMinutes(Number(event.target.value))}>
        <option value={15}>Last 15 minutes</option><option value={60}>Last hour</option>
        <option value={180}>Last 3 hours</option><option value={1440}>Last 24 hours</option>
      </select><ChevronDown size={14} /></label>
    </div>
    {error && <ErrorLine message={error} />}
    <div className="stat-strip">
      {stats.map(metric => <section className="metric" key={metric.label}><div className="metric-label">
        <span className={`metric-icon ${metric.tint}`}><metric.icon size={16} /></span>{metric.label}</div>
        <strong>{metric.value ?? "…"}</strong><small>{metric.hint}</small></section>)}
    </div>
    <div className="overview-grid">
      <SignalChart points={data?.chart ?? []} widthSeconds={data?.bucket_width ?? minutes * 2}
        openEvents={(start, end) => openLogs("", { start, end })} />
      <DemoPanel status={status} refresh={refresh} changeMode={changeMode} />
    </div>
    <div className="overview-bottom">
      <section className="panel activity-panel"><div className="panel-head">
        <div><h2><Server size={17} /> Service activity</h2><p>{modes[mode]} in the selected window</p></div>
        <button className="button quiet small" onClick={() => openLogs("", data ? { start: data.start } : null)}>Explore logs <ArrowRight size={14} /></button>
      </div>
        {data?.services.length ? <div className="service-list">
          <div className="service-row service-head"><span>Service</span><span>Events</span><span>Errors</span><span>Anomalies</span></div>
          {data.services.map(item => <button className="service-row" key={item.service}
            onClick={() => openLogs(item.service, { start: data.start })}><span><i />{item.service}</span>
            <span>{number(item.logs)}</span><span>{number(item.errors)}</span><span>{number(item.anomalies)}</span></button>)}
        </div> : <Empty title="No service activity" text="Connect a source or start the local demo." />}
      </section>
      <section className="panel incident-panel"><div className="panel-head"><div><h2><Waypoints size={17} /> Recent incidents</h2>
        <p>Grouped signals across the current mode</p></div>
        <button className="button quiet small" onClick={() => go("incidents")}>View all <ArrowRight size={14} /></button></div>
        <IncidentList items={data?.incidents.slice(0, 4) ?? []} open={openIncident} compact />
      </section>
    </div>
  </>;
}

function DemoPanel({ status, refresh, changeMode }: { status: Status | null; refresh: () => void; changeMode: (mode: Mode) => void }) {
  const [scenario, setScenario] = useState("database");
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const [result, setResult] = useState("");
  const enabled = status?.demo.active ?? false;

  async function control(action: string) {
    setPending(action); setError(""); setResult("");
    try {
      await api("/demo", { action, scenario: action === "trigger" ? scenario : "" });
      if (action === "start" || action === "reset") changeMode("demo");
      if (action === "trigger") setResult(`${status?.demo.scenarios[scenario]} queued.`);
      refresh();
    } catch (cause) { setError((cause as Error).message); }
    finally { setPending(""); }
  }

  return <section className="demo-panel">
    <div className="demo-title"><span className="demo-glyph"><FlaskConical size={20} /></span>
      <span className={`demo-status ${enabled ? "running" : ""}`}><i />{enabled ? "Running" : "Standby"}</span></div>
    <h2>Local demo</h2><p>Generate real application logs from a sample order service.</p>
    <label htmlFor="scenario">Failure scenario</label>
    <div className="select-wrap"><Bolt size={15} /><select id="scenario" value={scenario} onChange={event => setScenario(event.target.value)}>
      {Object.entries(status?.demo.scenarios ?? { database: "Database connection failure" }).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select><ChevronDown size={14} /></div>
    <div className="demo-actions">
      {!enabled ? <button className="button demo-button" disabled={!!pending || !status} onClick={() => control("start")}><CirclePlay size={16} />{pending ? "Starting…" : "Start demo"}</button>
        : <><button className="button demo-button" disabled={!!pending} onClick={() => control("trigger")}><Bolt size={16} />Run scenario</button>
          <button className="button demo-secondary" disabled={!!pending} onClick={() => control("stop")}><Square size={13} />Stop</button>
          <button className="button demo-secondary" disabled={!!pending} onClick={() => control("reset")}>Reset</button></>}
    </div>
    {error && <ErrorLine message={error} />}
    {result && <span className="demo-result" role="status">{result}</span>}
  </section>;
}

function Explorer({ mode, revision, selectedService, range, clearRange, open }: {
  mode: Mode; revision: number; selectedService: string; range: { start: number; end?: number } | null;
  clearRange: () => void; open: (row: LogEvent) => void;
}) {
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState("");
  const [severity, setSeverity] = useState("");
  const [verdict, setVerdict] = useState("");
  const [service, setService] = useState(selectedService);
  const [pages, setPages] = useState<string[]>([]);
  const { data, error } = useRemote<LogEvent[]>("/logs" + params({
    mode, start: range?.start, end: range?.end, service, q: query, severity, verdict, limit: 60, before: pages.at(-1),
  }), revision);
  function search(event: FormEvent) { event.preventDefault(); setQuery(draft); setPages([]); }
  return <>
    <PageTitle title="Log explorer" text="Search normalized events and open their original evidence." />
    <section className="panel explorer">
      <form className="filter-bar" onSubmit={search}>
        <label className="field search-field"><Search size={17} /><input placeholder="Search log messages" aria-label="Search log messages" value={draft} onChange={event => setDraft(event.target.value)} /></label>
        <input className="field service-filter" aria-label="Filter by service" placeholder="Service name" value={service} onChange={event => { setService(event.target.value); setPages([]); }} />
        <label className="select-wrap"><ListFilter size={15} /><select aria-label="Log severity" value={severity}
          onChange={event => { setSeverity(event.target.value); setPages([]); }}>
          <option value="">All levels</option>{["DEBUG", "INFO", "WARN", "ERROR", "CRITICAL", "UNKNOWN"].map(level => <option key={level}>{level}</option>)}
        </select><ChevronDown size={14} /></label>
        <label className="select-wrap"><select aria-label="Detection finding" value={verdict} onChange={event => { setVerdict(event.target.value); setPages([]); }}>
          <option value="">All findings</option>{["normal", "unusual", "anomaly", "known error", "uncertain"].map(value => <option key={value}>{value}</option>)}
        </select><ChevronDown size={14} /></label>
        <button className="button primary" type="submit">Search</button>
      </form>
      {range && <div className="range-filter">From {dateTime(range.start)}{range.end ? " to " + dateTime(range.end) : ""}
        <button className="button quiet small" onClick={() => { clearRange(); setPages([]); }}>Clear time filter</button></div>}
      {error && <ErrorLine message={error} />}
      {data ? <LogTable events={data} open={open} /> : !error && <Loading />}
      {!!data?.length && <div className="table-footer"><span>{data.length} displayed</span><div>
        <button className="button quiet small" disabled={!pages.length} onClick={() => setPages(history => history.slice(0, -1))}><ArrowLeft size={14} /> Newer</button>
        <button className="button quiet small" disabled={data.length < 60} onClick={() => {
          const row = data.at(-1)!; setPages(history => [...history, `${row.ts},${row.id}`]);
        }}>Older <ArrowRight size={14} /></button></div></div>}
    </section>
  </>;
}

function IncidentFeed({ mode, revision, open }: { mode: Mode; revision: number; open: (id: number) => void }) {
  const [query, setQuery] = useState("");
  const [severity, setSeverity] = useState("");
  const [status, setStatus] = useState("");
  const result = useRemote<Incident[]>("/incidents" + params({ mode, q: query, severity, status }), revision);
  return <>
    <PageTitle title="Incidents" text="Review the history of correlated service errors and anomalies." />
    <section className="panel">
      <div className="filter-bar">
        <label className="field search-field"><Search size={17} /><input aria-label="Search incidents" placeholder="Search title, service, or ID" value={query} onChange={event => setQuery(event.target.value)} /></label>
        <label className="select-wrap"><select aria-label="Incident severity" value={severity} onChange={event => setSeverity(event.target.value)}>
          <option value="">All severities</option>{["low", "medium", "high", "critical"].map(value => <option key={value}>{value}</option>)}</select><ChevronDown size={14} /></label>
        <label className="select-wrap"><select aria-label="Incident status" value={status} onChange={event => setStatus(event.target.value)}>
          <option value="">All statuses</option>{["open", "investigating", "resolved"].map(value => <option key={value}>{value}</option>)}</select><ChevronDown size={14} /></label>
      </div>
      {result.error && <ErrorLine message={result.error} />}
      {result.data ? <IncidentList items={result.data} open={open} /> : !result.error && <Loading />}
    </section>
  </>;
}
