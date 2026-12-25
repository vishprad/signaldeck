import { ArrowDownToLine, ArrowLeft, ChevronDown, ExternalLink, Play, Send } from "lucide-react";
import { type FormEvent, useState } from "react";
import { PageTitle, useRemote } from "./App";
import {
  type Analysis, type AssistantResponse, type Citation, type Detail, type LogEvent, type Match,
  type Mode, type SignalCoverage, type Source, type Status, api, clock, dateTime, id, modes, number, percent,
} from "./api";
import { Empty, ErrorLine, Loading, ModeTag, Severity } from "./ui";

function Citations({ items, method }: { items: Citation[]; method?: string }) {
  if (!items.length) return null;
  return <details className="result-details sources-result">
    <summary>Retrieved references <span className="detail-count">{items.length}</span></summary>
    <div className="reference-list">{items.map(item => <details key={item.id}>
      <summary><span>{item.heading}</span><small>{item.title}</small></summary>
      <p>{item.text}</p>
      <div className="reference-footer"><a href={item.url} target="_blank" rel="noreferrer">Open source <ExternalLink size={12} /></a>
        <span className="data-id">{item.id}</span></div>
    </details>)}</div>
    {method && <p className="retrieval-method">{method}</p>}
  </details>;
}

function AnalysisBody({ analysis }: { analysis: Analysis }) {
  return <div className="analysis-body">
    <p>{analysis.summary}</p>
    <h3>Possible cause</h3><p>{analysis.hypothesis}</p>
    {analysis.next_check && <><h3>Next check</h3><p>{analysis.next_check}</p></>}
    {!!(analysis.evidence.length || analysis.sources.length) && <details className="result-details initial-observations">
      <summary>Cited IDs</summary>
      {!!analysis.evidence.length && <p>Events <span className="data-id">{analysis.evidence.join(", ")}</span></p>}
      {!!analysis.sources.length && <p>References <span className="data-id">{analysis.sources.join(", ")}</span></p>}
    </details>}
  </div>;
}

function SimilarList({ items, open }: { items: Match[]; open: (value: number) => void }) {
  if (!items.length) return <Empty title="No earlier matches" />;
  return <div className="similar-list">{items.map(item => <button key={item.id} onClick={() => open(item.id)}>
    <div><strong>{item.title}</strong><span>{percent(item.similarity)} similarity</span></div>
    <p>{item.sample}</p><small>{id(item.id)} / {modes[item.mode]} / {item.method}</small>
  </button>)}</div>;
}

export function Investigation({ incidentId, revision, adaptive, back, analyze, open, openIncident, refresh }: {
  incidentId: number; revision: number; adaptive: boolean; back: () => void; analyze: (value: number) => void;
  open: (event: LogEvent) => void; openIncident: (value: number) => void; refresh: () => void;
}) {
  const result = useRemote<Detail>(`/incidents/${incidentId}`, revision);
  const [matches, setMatches] = useState<Match[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [updating, setUpdating] = useState(false);
  const [error, setError] = useState("");
  const [showContext, setShowContext] = useState(false);
  const [accepted, setAccepted] = useState("");
  const incident = result.data;

  async function acceptBaseline() {
    setUpdating(true); setError(""); setAccepted("");
    try {
      const response = await api<{ accepted_workloads: number }>(`/incidents/${incidentId}/accept-baseline`, {});
      setAccepted(response.accepted_workloads
        ? `New baseline accepted for ${response.accepted_workloads} degraded workload${response.accepted_workloads > 1 ? "s" : ""}. It applies after eight stable samples.`
        : "No workload of this service is currently degraded.");
      refresh();
    } catch (cause) { setError((cause as Error).message); }
    finally { setUpdating(false); }
  }

  async function findMatches() {
    setLoading(true); setError("");
    try { setMatches(await api<Match[]>(`/incidents/${incidentId}/similar`)); }
    catch (cause) { setError((cause as Error).message); }
    finally { setLoading(false); }
  }
  async function changeState(status: string) {
    setUpdating(true); setError("");
    try { await api(`/incidents/${incidentId}`, { status }, "PATCH"); refresh(); }
    catch (cause) { setError((cause as Error).message); }
    finally { setUpdating(false); }
  }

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
            <option value="open">Open</option><option value="investigating">Investigating</option><option value="resolved">Resolved</option>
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

const suggestions = [
  "Show me database errors from the last 30 minutes.",
  "Which service generated the most errors?",
  "How many authentication failures occurred?",
];

export function Assistant({ mode, incident, seeded, clearIncident, openIncident }: {
  mode: Mode; incident: number | null; seeded: string; clearIncident: () => void; openIncident: (id: number) => void;
}) {
  const [question, setQuestion] = useState(seeded);
  const [response, setResponse] = useState<AssistantResponse | null>(null);
  const [submitted, setSubmitted] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function ask(text: string) {
    if (!text.trim() || loading) return;
    setLoading(true); setError(""); setResponse(null); setSubmitted(text.trim());
    try {
      setResponse(await api<AssistantResponse>("/assistant", { question: text, incident_id: incident, mode }));
      setQuestion("");
    } catch (cause) { setError((cause as Error).message); }
    finally { setLoading(false); }
  }

  return <>
    <div className="page-heading"><PageTitle title="Troubleshooting assistant" /></div>
    <div className="panel assistant-grid">
      <section className="assistant-panel">
        <div className="panel-head"><h2>{incident ? id(incident) : modes[mode]}</h2>
          {incident && <button className="button quiet small" onClick={clearIncident}>Clear incident</button>}</div>
        <div className="assistant-content">
          {!submitted && <div className="assistant-starter">
            <h2>{incident ? "Investigate incident" : "Ask about your logs"}</h2>
            <div className="suggestions">{(incident ? [
              "What happened and what should I check first?", "What happened immediately before this incident?", "Have we encountered a similar problem previously?",
            ] : suggestions).map(text => <button key={text} onClick={() => ask(text)}>{text}</button>)}</div>
          </div>}
          {submitted && <div className="user-question">{submitted}</div>}
          {loading && <Loading text="Running investigation" />}
          {error && <ErrorLine message={error} />}
          {response && <div className="answer">
            {response.analysis ? <><AnalysisBody analysis={response.analysis} />
              <details className="result-details initial-observations"><summary>Initial observations</summary><p>{response.answer}</p></details></>
              : <p>{response.answer}</p>}
            {response.generation && !response.analysis && <p className="muted">{response.generation}</p>}
            {!!response.similar.length && <SimilarList items={response.similar} open={openIncident} />}
          </div>}
        </div>
        <form className="assistant-form" onSubmit={event => { event.preventDefault(); void ask(question); }}>
          <label className="field"><input aria-label="Ask a question" value={question} onChange={event => setQuestion(event.target.value)}
            placeholder="Ask about a service, error, or incident…" maxLength={500} /></label>
          <button className="button primary" disabled={!question.trim() || loading}><Send size={14} /> Ask</button>
        </form>
      </section>
      <aside className="assistant-inspector">
        <div className="panel-head"><h2>Investigation details</h2></div>
        {!response && <Empty title={loading ? "Waiting for results" : "No investigation yet"} />}
        {response && <>
          {!!response.rows.length && <details className="result-details" open={!!response.analysis || !response.trace.length}>
            <summary>Supporting records <span className="detail-count">{response.rows.length}</span></summary>
            <div className="result-records">{response.rows.map((row, index) =>
              <div key={index}><strong>{row.id ? `E-${row.id} / ` : ""}{String(row.service ?? "Result")}</strong>
                <span>{row.message ?? (row.errors !== undefined ? `${row.errors} errors` : `${row.matches} matches`)}</span></div>)}</div>
          </details>}
          <Citations items={response.sources} method={response.retrieval} />
          {!!response.trace.length && <details className="result-details trace-panel">
            <summary>Execution trace <span className="detail-count">{response.trace.length}</span></summary>
            <ol className="trace-list">{response.trace.map((step, index) =>
              <li key={step.tool + index}><div><strong>{step.tool.replaceAll("_", " ")}</strong>
                <p>{step.result}</p><small>{step.status && step.status !== "ok" ? `${step.status} / ` : ""}
                  {step.records} records / {step.elapsed_ms} ms</small></div></li>)}</ol>
          </details>}
          {response.query && <details className="result-details"><summary>Read-only query</summary>
            <pre>{response.query.sql}{"\n\n"}{JSON.stringify(response.query.parameters)}</pre></details>}
        </>}
      </aside>
    </div>
  </>;
}

const signalNames: [keyof SignalCoverage, string][] = [
  ["levels", "levels"], ["status", "status codes"], ["durations", "durations"], ["sizes", "sizes"],
  ["outcomes", "outcomes"], ["integrity", "integrity"], ["markers", "release markers"],
];

function SignalList({ coverage }: { coverage?: SignalCoverage }) {
  if (!coverage?.records) return <span className="muted">No records yet</span>;
  return <ul className="signal-list" aria-label="Detection inputs present in recent records">
    {signalNames.map(([key, label]) => <li key={key} className={coverage[key] ? "present" : "absent"}
      title={coverage[key] ? `${coverage[key]} of ${coverage.records} recent records` : "Not present: failures that need this signal cannot be detected"}>
      {label}</li>)}
  </ul>;
}

export function Sources({ status, revision, refresh, chooseMode, explore }: {
  status: Status | null; revision: number; refresh: () => void; chooseMode: (mode: Mode) => void; explore: () => void;
}) {
  const result = useRemote<Source[]>("/sources", revision);
  const [connect, setConnect] = useState<"watch" | "import">("watch");
  const [path, setPath] = useState("");
  const [label, setLabel] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [speed, setSpeed] = useState(10);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const live = result.data?.filter(row => row.mode === "live") ?? [];
  const imports = result.data?.filter(row => row.mode === "historical") ?? [];

  async function perform(action: () => Promise<void>) {
    setPending(true); setError(""); setMessage("");
    try { await action(); refresh(); } catch (cause) { setError((cause as Error).message); }
    finally { setPending(false); }
  }
  function add(event: FormEvent) {
    event.preventDefault();
    void perform(async () => { await api("/sources", { path, label }); setMessage("Log source added."); setPath(""); setLabel(""); });
  }
  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file) return;
    const form = event.currentTarget;
    void perform(async () => {
      const payload = new FormData(); payload.set("file", file);
      const response = await api<{ inserted: number }>("/import", payload);
      setMessage(`${number(response.inserted)} records imported.`); setFile(null); form.reset();
    });
  }

  return <>
    <div className="page-heading"><PageTitle title="Sources" /></div>
    {(error || result.error) && <ErrorLine message={error || result.error} />}
    {message && <p className="success-line" role="status">{message}</p>}
    <div className="source-grid">
      <div className="source-main">
        <section className="panel source-list">
          <div className="panel-head"><h2>Live sources</h2><span className="mono muted">{live.length}</span></div>
          {live.length ? <div className="table-scroll"><table className="source-table">
            <thead><tr><th>Source</th><th>Status</th><th>Signals in recent records</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>{live.map(row => <tr key={row.id}><th scope="row">{row.label}<small className="mono">{row.path}</small></th>
              <td><span className={`state ${row.state === "monitoring" ? "positive" : ""}`}>{row.state}</span></td>
              <td><SignalList coverage={row.signals} /></td>
              <td><button className="button quiet small" disabled={pending} onClick={() => void perform(async () => {
                await api(`/sources/${row.id}`, { active: !row.active }, "PATCH");
              })}>{row.active ? "Pause" : "Resume"}</button></td>
            </tr>)}</tbody>
          </table></div> : result.data ? <Empty title="No live sources" /> : !result.error && <Loading />}
        </section>
        <section className="panel source-list">
          <div className="panel-head"><h2>Historical imports</h2>
            <label className="select-wrap"><select aria-label="Replay speed" value={speed} onChange={event => setSpeed(Number(event.target.value))}>
              {[1, 5, 10, 25, 100].map(value => <option key={value} value={value}>{value} events/s</option>)}</select><ChevronDown size={14} /></label></div>
          <p className="section-foot muted">{status?.replay.active ? `${status.replay.remaining} of ${status.replay.total} events remaining` : "Replay preserves recorded event times."}</p>
          {imports.length ? <div className="table-scroll"><table className="source-table">
            <thead><tr><th>Import</th><th>Imported</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>{imports.map(row => <tr key={row.id}><th scope="row">{row.label}</th><td className="mono">{dateTime(row.created)}</td>
              <td className="table-actions"><button className="button quiet small" onClick={() => { chooseMode("historical"); explore(); }}>View historical logs</button>
                <button className="button quiet small" disabled={pending || !!status?.replay.active} onClick={() => void perform(async () => {
                  await api("/replay", { source_id: row.id, speed }); chooseMode("replay"); setMessage("Replay started.");
                })}><Play size={12} /> Replay</button></td>
            </tr>)}</tbody>
          </table></div> : result.data ? <Empty title="No historical imports" /> : !result.error && <Loading />}
        </section>
      </div>
      <section className="panel connect-panel">
        <div className="panel-head"><h2>Connect data</h2></div>
        <div className="section-nav" aria-label="Connection method">
          <button aria-pressed={connect === "watch"} onClick={() => setConnect("watch")}>Watch file</button>
          <button aria-pressed={connect === "import"} onClick={() => setConnect("import")}>Import</button>
        </div>
        <form className="padded source-form" onSubmit={add} hidden={connect !== "watch"}>
          <label>File or directory<input className="field mono" aria-label="File or directory" placeholder="/path/to/app.log" value={path} onChange={event => setPath(event.target.value)} required /></label>
          <label>Display name <span className="optional">Optional</span><input className="field" value={label} onChange={event => setLabel(event.target.value)} maxLength={100} /></label>
          <button className="button primary" disabled={pending || !path.trim()}>Add source</button>
        </form>
        <form className="padded source-form" onSubmit={upload} hidden={connect !== "import"}>
          <label>Log file<input className="field" aria-label="Log file" type="file" onChange={event => setFile(event.target.files?.[0] ?? null)} required /></label>
          <p className="muted">Text, JSON Lines, or system logs up to 5 MiB.</p>
          <button className="button primary" disabled={pending || !file}>Import logs</button>
        </form>
      </section>
    </div>
  </>;
}
