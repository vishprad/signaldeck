import {
  ArrowLeft, ArrowRight, AudioLines, ChartNoAxesCombined, ChevronDown,
  FlaskConical, Layers3, Logs, Menu, Search, Sparkles, Waypoints,
} from "lucide-react";
import { type CSSProperties, type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import {
  type Dashboard, type Incident, type LogEvent, type Mode, type Status, api, dateTime, modes, number, params, percent,
} from "./api";
import { SignalChart } from "./SignalChart";
import { Empty, ErrorLine, Evidence, EvidenceContent, IncidentList, Loading, LogTable } from "./ui";
import { Assistant, Investigation, Sources } from "./views";
import { EvaluationView } from "./Evaluation";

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
        </div>
      </header>

      <main className="main-content">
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

export function PageTitle({ title }: { title: string }) {
  return <h1 className="page-title">{title}</h1>;
}

function Overview({ data, error, minutes, setMinutes, status, refresh, changeMode, openLogs, openIncident, go }: {
  data: Dashboard | null; error: string; minutes: number; setMinutes: (n: number) => void; status: Status | null;
  refresh: () => void; changeMode: (mode: Mode) => void;
  openLogs: (service: string, range: { start: number; end?: number } | null) => void;
  openIncident: (id: number) => void; go: (page: Page) => void;
}) {
  const stats = [
    { label: "Ingested events", value: data && number(data.events), note: data && `${number(data.ingested_per_minute)} in the last min` },
    { label: "Error rate", value: data && percent(data.events ? data.errors / data.events : 0), note: data && `${number(data.errors)} errors`, tone: "error" },
    { label: "Anomalies", value: data && number(data.anomalies), tone: "anomaly" },
    { label: "Active incidents", value: data && number(data.open_incidents) },
  ];
  const peak = Math.max(1, ...(data?.services.map(item => item.logs) ?? []));
  return <>
    <div className="page-heading">
      <PageTitle title="Operations overview" />
      <label className="select-wrap window-select"><select aria-label="Time window" value={minutes} onChange={event => setMinutes(Number(event.target.value))}>
        <option value={15}>Last 15 minutes</option><option value={60}>Last hour</option>
        <option value={180}>Last 3 hours</option><option value={1440}>Last 24 hours</option>
      </select><ChevronDown size={14} /></label>
    </div>
    {error && <ErrorLine message={error} />}
    <dl className="stat-strip">
      {stats.map(metric => <div className={`metric ${metric.tone ?? ""}`} key={metric.label}>
        <dt>{metric.label}</dt><dd>{metric.value ?? "—"}</dd>{metric.note && <small>{metric.note}</small>}
      </div>)}
    </dl>
    <div className="overview-grid">
      <div className="overview-main">
        <SignalChart points={data?.chart ?? []} widthSeconds={data?.bucket_width ?? minutes * 2}
          openEvents={(start, end) => openLogs("", { start, end })} />
        <section className="panel activity-panel">
          <div className="panel-head"><h2>Service activity</h2>
            <button className="button quiet small" onClick={() => openLogs("", data ? { start: data.start } : null)}>Explore logs <ArrowRight size={13} /></button>
          </div>
          {data?.services.length ? <div className="table-scroll"><table className="service-table">
            <thead><tr><th>Service</th><th>Events</th><th>Errors</th><th>Anomalies</th></tr></thead>
            <tbody>{data.services.map(item => <tr key={item.service}>
              <th scope="row"><button className="text-link" onClick={() => openLogs(item.service, { start: data.start })}>{item.service}</button></th>
              <td><span className="service-volume"><i aria-hidden="true" style={{ "--ratio": item.logs / peak } as CSSProperties} />{number(item.logs)}</span></td>
              <td>{number(item.errors)}</td><td>{number(item.anomalies)}</td>
            </tr>)}</tbody>
          </table></div> : <Empty title="No activity in this window" action={<button className="button quiet small" onClick={() => go("sources")}>Manage sources</button>} />}
        </section>
      </div>
      <aside className="overview-side">
        <section className="panel incident-panel"><div className="panel-head"><h2>Recent incidents</h2>
          <button className="button quiet small" onClick={() => go("incidents")}>View all</button></div>
          <IncidentList items={data?.incidents.slice(0, 5) ?? []} open={openIncident} compact />
        </section>
        <DemoPanel status={status} refresh={refresh} changeMode={changeMode} />
      </aside>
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

  return <section className="panel demo-panel">
    <div className="panel-head"><h2>Demo controls</h2><span className={`state ${enabled ? "positive" : ""}`}>{enabled ? "Running" : "Idle"}</span></div>
    <div className="demo-body">
      <label className="select-wrap"><select aria-label="Failure scenario" value={scenario} onChange={event => setScenario(event.target.value)}>
        {Object.entries(status?.demo.scenarios ?? { database: "Database connection failure" }).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select><ChevronDown size={14} /></label>
      <div className="demo-actions">
        {!enabled ? <button className="button primary" disabled={!!pending || !status} onClick={() => control("start")}>{pending ? "Starting…" : "Start demo"}</button>
          : <><button className="button primary" disabled={!!pending} onClick={() => control("trigger")}>Run scenario</button>
            <button className="button quiet" disabled={!!pending} onClick={() => control("stop")}>Stop</button>
            <button className="button quiet" disabled={!!pending} onClick={() => control("reset")}>Reset</button></>}
      </div>
      {error && <ErrorLine message={error} />}
      {result && <span className="demo-result" role="status">{result}</span>}
    </div>
  </section>;
}

function Explorer({ mode, revision, selectedService, range, clearRange }: {
  mode: Mode; revision: number; selectedService: string; range: { start: number; end?: number } | null;
  clearRange: () => void;
}) {
  const [selected, setSelected] = useState<LogEvent | null>(null);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState("");
  const [severity, setSeverity] = useState("");
  const [verdict, setVerdict] = useState("");
  const [service, setService] = useState(selectedService);
  const [pages, setPages] = useState<string[]>([]);
  const inspector = useRef<HTMLElement>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  const { data, error } = useRemote<LogEvent[]>("/logs" + params({
    mode, start: range?.start, end: range?.end, service, q: query, severity, verdict, limit: 60, before: pages.at(-1),
  }), revision);
  useEffect(() => {
    if (!selected) return;
    inspector.current?.focus({ preventScroll: true });
    if (window.matchMedia("(max-width: 820px)").matches) inspector.current?.scrollIntoView({ block: "nearest" });
  }, [selected]);
  function open(event: LogEvent) {
    previousFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setSelected(event);
  }
  function close() {
    setSelected(null);
    previousFocus.current?.focus();
  }
  function search(event: FormEvent) { event.preventDefault(); setQuery(draft); setPages([]); }
  return <>
    <div className="page-heading"><PageTitle title="Log explorer" /></div>
    <section className="panel explorer">
      <form className="filter-bar" onSubmit={search}>
        <label className="field search-field"><Search size={17} /><input placeholder="Search log messages" aria-label="Search log messages" value={draft} onChange={event => setDraft(event.target.value)} /></label>
        <input className="field service-filter" aria-label="Filter by service" placeholder="Service name" value={service} onChange={event => { setService(event.target.value); setPages([]); }} />
        <label className="select-wrap"><select aria-label="Log severity" value={severity}
          onChange={event => { setSeverity(event.target.value); setPages([]); }}>
          <option value="">All levels</option>{["DEBUG", "INFO", "WARN", "ERROR", "CRITICAL", "UNKNOWN"].map(level => <option key={level}>{level}</option>)}
        </select><ChevronDown size={14} /></label>
        <label className="select-wrap"><select aria-label="Detection finding" value={verdict} onChange={event => { setVerdict(event.target.value); setPages([]); }}>
          <option value="">All findings</option>{["normal", "unusual", "diagnostic", "anomaly", "known error", "workload shift", "uncertain"].map(value => <option key={value}>{value}</option>)}
        </select><ChevronDown size={14} /></label>
        <button className="button primary" type="submit">Search</button>
      </form>
      {range && <div className="range-filter">From {dateTime(range.start)}{range.end ? " to " + dateTime(range.end) : ""}
        <button className="button quiet small" onClick={() => { clearRange(); setPages([]); }}>Clear time filter</button></div>}
      {error && <ErrorLine message={error} />}
      <div className={`explorer-workspace ${selected ? "with-evidence" : ""}`}>
        <div className="explorer-results">
          {data ? <LogTable events={data} selected={selected?.id} open={open} /> : !error && <Loading />}
          {!!data?.length && <div className="table-footer"><span>{data.length} displayed</span><div>
            <button className="button quiet small" disabled={!pages.length} onClick={() => setPages(history => history.slice(0, -1))}><ArrowLeft size={14} /> Newer</button>
            <button className="button quiet small" disabled={data.length < 60} onClick={() => {
              const row = data.at(-1)!; setPages(history => [...history, `${row.ts},${row.id}`]);
            }}>Older <ArrowRight size={14} /></button></div></div>}
        </div>
        {selected && <aside className="explorer-evidence" aria-label="Selected log" ref={inspector} tabIndex={-1}
          onKeyDown={event => { if (event.key === "Escape") close(); }}>
          <div className="panel-head"><h2>Log E-{selected.id}</h2><button className="button quiet small" onClick={close}>Close</button></div>
          <EvidenceContent event={selected} />
        </aside>}
      </div>
    </section>
  </>;
}

function IncidentFeed({ mode, revision, open, selected, children }: {
  mode: Mode; revision: number; open: (id: number) => void; selected: number | null; children: ReactNode;
}) {
  const [query, setQuery] = useState("");
  const [severity, setSeverity] = useState("");
  const [status, setStatus] = useState("");
  const result = useRemote<Incident[]>("/incidents" + params({ mode, q: query, severity, status }), revision);
  return <>
    <div className="page-heading"><PageTitle title="Incidents" /></div>
    <div className={`incident-workspace ${selected !== null ? "has-investigation" : ""}`}>
      <section className="panel incident-inbox" aria-label="Incident inbox">
        <div className="filter-bar">
          <label className="field search-field"><Search size={15} /><input aria-label="Search incidents" placeholder="Search title, service, or ID" value={query} onChange={event => setQuery(event.target.value)} /></label>
          <label className="select-wrap"><select aria-label="Incident severity" value={severity} onChange={event => setSeverity(event.target.value)}>
            <option value="">All severities</option>{["low", "medium", "high", "critical"].map(value => <option key={value}>{value}</option>)}</select><ChevronDown size={14} /></label>
          <label className="select-wrap"><select aria-label="Incident status" value={status} onChange={event => setStatus(event.target.value)}>
            <option value="">All statuses</option>{["open", "investigating", "resolved"].map(value => <option key={value}>{value}</option>)}</select><ChevronDown size={14} /></label>
        </div>
        {result.error && <ErrorLine message={result.error} />}
        {result.data ? <IncidentList items={result.data} open={open} compact={selected !== null} selected={selected} /> : !result.error && <Loading />}
      </section>
      {children && <article className="incident-detail">{children}</article>}
    </div>
  </>;
}
