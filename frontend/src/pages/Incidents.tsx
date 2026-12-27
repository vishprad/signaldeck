import { ArrowDownToLine, ArrowLeft, ChevronDown, Search } from "lucide-react";
import { type ReactNode, useState } from "react";
import { type Detail, type Incident, type LogEvent, type Match, type Mode, api, clock, dateTime, id, params } from "../api";
import { AnalysisBody, Citations, SimilarList } from "../components/analysis";
import { PageTitle } from "../components/PageTitle";
import { Empty, ErrorLine, IncidentList, Loading, ModeTag, Severity } from "../components/ui";
import { incidentSeverities, incidentStatusLabels, incidentStatuses } from "../constants";
import { useAction } from "../hooks/useAction";
import { useRemote } from "../hooks/useRemote";

export function IncidentFeed({ mode, revision, open, selected, children }: {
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
            <option value="">All severities</option>{incidentSeverities.map(value => <option key={value}>{value}</option>)}</select><ChevronDown size={14} /></label>
          <label className="select-wrap"><select aria-label="Incident status" value={status} onChange={event => setStatus(event.target.value)}>
            <option value="">All statuses</option>{incidentStatuses.map(value => <option key={value}>{value}</option>)}</select><ChevronDown size={14} /></label>
        </div>
        {result.error && <ErrorLine message={result.error} />}
        {result.data ? <IncidentList items={result.data} open={open} compact={selected !== null} selected={selected} /> : !result.error && <Loading />}
      </section>
      {children && <article className="incident-detail">{children}</article>}
    </div>
  </>;
}

export function Investigation({ incidentId, revision, adaptive, back, analyze, open, openIncident, refresh }: {
  incidentId: number; revision: number; adaptive: boolean; back: () => void; analyze: (value: number) => void;
  open: (event: LogEvent) => void; openIncident: (value: number) => void; refresh: () => void;
}) {
  const result = useRemote<Detail>(`/incidents/${incidentId}`, revision);
  const [matches, setMatches] = useState<Match[] | null>(null);
  const [showContext, setShowContext] = useState(false);
  const [accepted, setAccepted] = useState("");
  const { run, error, isRunning } = useAction();
  const loading = isRunning("similar");
  const updating = isRunning("update");
  const incident = result.data;

  function acceptBaseline() {
    setAccepted("");
    return run("update", async () => {
      const response = await api<{ accepted_workloads: number }>(`/incidents/${incidentId}/accept-baseline`, {});
      setAccepted(response.accepted_workloads
        ? `New baseline accepted for ${response.accepted_workloads} degraded workload${response.accepted_workloads > 1 ? "s" : ""}. It applies after eight stable samples.`
        : "No workload of this service is currently degraded.");
      refresh();
    });
  }
  const findMatches = () => run("similar", async () => setMatches(await api<Match[]>(`/incidents/${incidentId}/similar`)));
  const changeState = (status: string) => run("update", async () => {
    await api(`/incidents/${incidentId}`, { status }, "PATCH");
    refresh();
  });

  return <>
    <button className="button quiet small back" onClick={back}><ArrowLeft size={14} /> All incidents</button>
    {result.error && <ErrorLine message={result.error} />}
    {!incident && !result.error && <Loading />}
    {incident && <>
      <header className="incident-heading">
        <div className="detail-tags"><span className="data-id">{id(incident.id)}</span><Severity value={incident.severity} /><ModeTag value={incident.mode} /></div>
        <h2 className="incident-title">{incident.title}</h2>
        <p className="incident-metadata"><span>{incident.service}</span><span>First seen <time>{dateTime(incident.started)}</time></span><span>{incident.count} supporting signals</span></p>
        <div className="heading-actions">
          <label className="select-wrap"><select aria-label="Change incident status" value={incident.status} disabled={updating}
            onChange={event => changeState(event.target.value)}>
            {incidentStatuses.map(value => <option key={value} value={value}>{incidentStatusLabels[value]}</option>)}
          </select><ChevronDown size={14} /></label>
          <a className="button quiet" href={`/api/incidents/${incident.id}/report`}><ArrowDownToLine size={14} /> Report</a>
          {adaptive && incident.mode === "live" && incident.family === "latency" && incident.status !== "resolved" &&
            <button className="button quiet" disabled={updating} onClick={acceptBaseline}
              title="Use only when the slowdown is an intended change, such as a new release or workload.">Accept as new baseline</button>}
          <button className="button primary" onClick={() => analyze(incident.id)}>Investigate with AI</button>
        </div>
      </header>
      {error && <ErrorLine message={error} />}
      {accepted && <p className="success-line" role="status">{accepted}</p>}
      <div className="investigation-grid">
        <section className="timeline-panel">
          <div className="panel-head"><h2>Incident timeline</h2>
            <button className="button quiet small" aria-pressed={showContext} onClick={() => setShowContext(value => !value)}>{showContext ? "Hide context" : "Include context"}</button></div>
          <ol className="timeline">
            {[...incident.events, ...(showContext ? incident.context : [])].sort((a, b) => a.ts - b.ts || a.id - b.id).map(row =>
              <li key={row.id}><time className="mono">{clock(row.ts)}</time><button onClick={() => open(row)}>
                <span className="timeline-title"><Severity value={row.severity} /><strong>{row.service}</strong><small className="mono">E-{row.id}</small></span>
                <span className="timeline-message">{row.message}</span>{row.duration != null && <small>{row.duration} ms</small>}
              </button></li>)}
          </ol>
          {incident.count > incident.events.length && <p className="muted section-foot">Showing the first {incident.events.length} supporting events.</p>}
        </section>
        <aside className="investigation-aside">
          <section className="investigated-analysis">
            <div className="panel-head"><h2>Saved analysis</h2></div>
            {incident.analysis ? <div className="padded"><AnalysisBody analysis={incident.analysis.analysis} />
              <Citations items={incident.analysis.sources} method={incident.analysis.retrieval} /></div>
              : <Empty title="No saved analysis" />}
          </section>
          <section className="history-panel">
            <div className="panel-head"><h2>Similar incidents</h2></div>
            {loading ? <Loading text="Searching incident history" /> : matches
              ? <SimilarList items={matches} open={openIncident} />
              : <div className="padded"><button className="button quiet" onClick={findMatches}>Search history</button></div>}
          </section>
        </aside>
      </div>
    </>}
  </>;
}
