import {
  ArrowDownToLine, ArrowLeft, ArrowRight, BookOpen, ChevronDown, Database, FileText, FolderInput,
  ListChecks, Play, Search, Send, Sparkles, Waypoints,
} from "lucide-react";
import { type FormEvent, useState } from "react";
import { PageTitle, useRemote } from "./App";
import {
  type Analysis, type AssistantResponse, type Citation, type Detail, type Evaluation, type LogEvent, type Match,
  type Mode, type Source, type Status, api, clock, dateTime, id, modes, number, percent,
} from "./api";
import { Empty, ErrorLine, Loading, ModeTag, Severity } from "./ui";

function Citations({ items, method }: { items: Citation[]; method?: string }) {
  if (!items.length) return null;
  return <section className="sources-result">
    <h3><BookOpen size={17} /> Retrieved references</h3>{method && <p className="muted">{method}</p>}
    <div className="reference-list">{items.map(item => <details key={item.id}>
      <summary><span>{item.heading}</span><small>{item.title}</small></summary>
      <p>{item.text}</p><a href={item.url} target="_blank" rel="noreferrer">Open source <ArrowRight size={13} /></a>
      <span className="data-id">{item.id}</span>
    </details>)}</div>
  </section>;
}

function AnalysisBody({ analysis }: { analysis: Analysis }) {
  return <div className="analysis-body">
    <p>{analysis.summary}</p>
    <h3>Possible cause</h3><p>{analysis.hypothesis}</p>
    {analysis.next_check && <><h3>Next check</h3><p>{analysis.next_check}</p></>}
    <p className="data-id">{[...analysis.evidence, ...analysis.sources].join(" · ")}</p>
  </div>;
}

function SimilarList({ items, open }: { items: Match[]; open: (value: number) => void }) {
  if (!items.length) return <Empty title="No earlier matches" text="Similar incidents appear as your local history grows." />;
  return <div className="similar-list">{items.map(item => <button key={item.id} onClick={() => open(item.id)}>
    <div><strong>{item.title}</strong><span>{percent(item.similarity)} similarity</span></div>
    <p>{item.sample}</p><small>{id(item.id)} · {modes[item.mode]} · {item.method}</small>
  </button>)}</div>;
}

export function Investigation({ incidentId, revision, back, analyze, open, openIncident, refresh }: {
  incidentId: number; revision: number; back: () => void; analyze: (value: number) => void;
  open: (event: LogEvent) => void; openIncident: (value: number) => void; refresh: () => void;
}) {
  const result = useRemote<Detail>(`/incidents/${incidentId}`, revision);
  const [matches, setMatches] = useState<Match[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [updating, setUpdating] = useState(false);
  const [error, setError] = useState("");
  const [showContext, setShowContext] = useState(false);
  const incident = result.data;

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
    <button className="button quiet back" onClick={back}><ArrowLeft size={16} /> All incidents</button>
    {result.error && <ErrorLine message={result.error} />}
    {!incident && !result.error && <Loading />}
    {incident && <>
      <div className="page-heading incident-heading">
        <div><div className="detail-tags"><span className="data-id">{id(incident.id)}</span><Severity value={incident.severity} /><ModeTag value={incident.mode} /></div>
          <PageTitle title={incident.title} text={`${incident.service} · First seen ${dateTime(incident.started)} · ${incident.count} supporting signals`} /></div>
        <div className="heading-actions">
          <label className="select-wrap"><select aria-label="Change incident status" value={incident.status} disabled={updating}
            onChange={event => changeState(event.target.value)}>
            <option value="open">Open</option><option value="investigating">Investigating</option><option value="resolved">Resolved</option>
          </select><ChevronDown size={14} /></label>
          <a className="button quiet" href={`/api/incidents/${incident.id}/report`}><ArrowDownToLine size={16} /> Report</a>
          <button className="button primary" onClick={() => analyze(incident.id)}><Sparkles size={16} /> Investigate with AI</button>
        </div>
      </div>
      {error && <ErrorLine message={error} />}
      <div className="investigation-grid">
        <section className="panel timeline-panel">
          <div className="panel-head"><div><h2><Waypoints size={18} /> Incident timeline</h2><p>Chronological observations</p></div>
            <button className="button quiet small" aria-pressed={showContext} onClick={() => setShowContext(value => !value)}>{showContext ? "Hide context" : "Include context"}</button></div>
          <ol className="timeline">
            {[...incident.events, ...(showContext ? incident.context : [])].sort((a, b) => a.ts - b.ts || a.id - b.id).map(row =>
              <li key={row.id}><time className="mono">{clock(row.ts)}</time><button onClick={() => open(row)}>
                <span className="timeline-title"><Severity value={row.severity} /><strong>{row.service}</strong><small>E-{row.id}</small></span>
                <span>{row.message}</span>{row.duration != null && <small>{row.duration} ms</small>}
              </button></li>)}
          </ol>
          {incident.count > incident.events.length && <p className="muted section-foot">Showing the first {incident.events.length} supporting events.</p>}
        </section>
        <div className="investigation-aside">
          <section className="panel investigated-analysis">
            <div className="panel-head"><div><h2><Sparkles size={18} /> Incident analysis</h2><p>Observations and possible causes</p></div></div>
            {incident.analysis ? <div className="padded"><AnalysisBody analysis={incident.analysis.analysis} />
              <Citations items={incident.analysis.sources} method={incident.analysis.retrieval} /></div>
              : <Empty title="Analysis available on request" text="Investigate with AI to retrieve documentation and check the supporting events." />}
          </section>
          <section className="panel history-panel">
            <div className="panel-head"><div><h2><Search size={18} /> Similar incidents</h2><p>Earlier observations from this workspace</p></div></div>
            {loading ? <Loading text="Searching incident history" /> : matches
              ? <SimilarList items={matches} open={openIncident} />
              : <div className="padded"><button className="button quiet" onClick={findMatches}>Search history <ArrowRight size={15} /></button></div>}
          </section>
        </div>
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
    <PageTitle title="Troubleshooting assistant" text="Query stored logs and investigate incidents with local evidence." />
    <div className="assistant-grid">
      <section className="panel assistant-panel">
        <div className="panel-head"><div><h2><Sparkles size={18} /> Ask SignalDeck</h2>
          <p>{incident ? `Investigating ${id(incident)}` : `Query scope: ${modes[mode]}`}</p></div>
          {incident && <button className="button quiet small" onClick={clearIncident}>Clear incident</button>}</div>
        <div className="assistant-content">
          {!submitted && <div className="assistant-starter"><span className="starter-icon"><Sparkles size={23} /></span>
            <h2>{incident ? "Investigate this incident" : "What would you like to find?"}</h2>
            <div className="suggestions">{(incident ? [
              "What happened and what should I check first?", "What happened immediately before this incident?", "Have we encountered a similar problem previously?",
            ] : suggestions).map(text => <button key={text} onClick={() => ask(text)}>{text}<ArrowRight size={15} /></button>)}</div>
          </div>}
          {submitted && <div className="user-question">{submitted}</div>}
          {loading && <Loading text="Collecting evidence and running tools" />}
          {error && <ErrorLine message={error} />}
          {response && <div className="answer">
            <p>{response.answer}</p>
            {response.analysis && <AnalysisBody analysis={response.analysis} />}
            {response.generation && <p className="muted">{response.generation}</p>}
            {!!response.rows.length && <details className="result-details" open={response.rows.length < 9}>
              <summary>Supporting records ({response.rows.length})</summary>
              <div className="result-records">{response.rows.map((row, index) =>
                <div key={index}><strong>{row.id ? `E-${row.id} · ` : ""}{String(row.service ?? "Result")}</strong>
                  <span>{row.message ?? (row.errors !== undefined ? `${row.errors} errors` : `${row.matches} matches`)}</span></div>)}</div>
            </details>}
            {!!response.similar.length && <SimilarList items={response.similar} open={openIncident} />}
            <Citations items={response.sources} method={response.retrieval} />
            {response.query && <details className="result-details"><summary>Read-only query</summary>
              <pre>{response.query.sql}{"\n\n"}{JSON.stringify(response.query.parameters)}</pre></details>}
          </div>}
        </div>
        <form className="assistant-form" onSubmit={event => { event.preventDefault(); void ask(question); }}>
          <label className="field"><input aria-label="Ask a question" value={question} onChange={event => setQuestion(event.target.value)}
            placeholder="Ask about a service, error, or incident…" maxLength={500} /></label>
          <button className="button primary" disabled={!question.trim() || loading}><Send size={16} /> Ask</button>
        </form>
      </section>
      <section className="panel trace-panel"><div className="panel-head"><div><h2><ListChecks size={18} /> Execution trace</h2>
        <p>Tools used for this answer</p></div></div>
        {response?.trace.length ? <ol className="trace-list">{response.trace.map((step, index) =>
          <li key={step.tool + index}><span>{index + 1}</span><div><strong>{step.tool.replaceAll("_", " ")}</strong>
            <p>{step.result}</p><small>{step.records} records · {step.elapsed_ms} ms</small></div></li>)}</ol>
          : <Empty title="No tools run yet" text="Ask a question to see the tool calls and the records they returned." />}
      </section>
    </div>
  </>;
}

export function Sources({ status, revision, refresh, chooseMode, explore }: {
  status: Status | null; revision: number; refresh: () => void; chooseMode: (mode: Mode) => void; explore: () => void;
}) {
  const result = useRemote<Source[]>("/sources", revision);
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
    <PageTitle title="Sources" text="Watch local files, import historical data, or replay an import at a controlled rate." />
    {(error || result.error) && <ErrorLine message={error || result.error} />}
    {message && <p className="success-line" role="status">{message}</p>}
    <div className="source-grid">
      <section className="panel">
        <div className="panel-head"><div><h2><FolderInput size={18} /> Watch a local path</h2><p>New log entries arrive automatically.</p></div></div>
        <form className="padded source-form" onSubmit={add}>
          <label>File or directory<input className="field" aria-label="File or directory" placeholder="/path/to/app.log" value={path} onChange={event => setPath(event.target.value)} required /></label>
          <label>Display name<input className="field" placeholder="Optional" value={label} onChange={event => setLabel(event.target.value)} maxLength={100} /></label>
          <button className="button primary" disabled={pending || !path.trim()}>Add source <ArrowRight size={16} /></button>
        </form>
      </section>
      <section className="panel">
        <div className="panel-head"><div><h2><Database size={18} /> Import historical logs</h2><p>Text, JSON Lines, and system logs up to 5 MiB.</p></div></div>
        <form className="padded source-form" onSubmit={upload}>
          <label>Log file<input className="field" aria-label="Log file" type="file" onChange={event => setFile(event.target.files?.[0] ?? null)} required /></label>
          <button className="button primary" disabled={pending || !file}>Import logs <ArrowRight size={16} /></button>
        </form>
      </section>
    </div>
    <section className="panel source-list">
      <div className="panel-head"><div><h2>Live sources</h2><p>Files and directories registered for monitoring</p></div></div>
      {live.length ? live.map(row => <div className="source-row" key={row.id}><FileText size={18} />
        <span><strong>{row.label}</strong><small>{row.path}</small></span><span className="source-state">{row.state}</span>
        <button className="button quiet small" disabled={pending} onClick={() => void perform(async () => {
          await api(`/sources/${row.id}`, { active: !row.active }, "PATCH");
        })}>{row.active ? "Pause" : "Resume"}</button></div>) : <Empty title="No live sources" text="Add a local path to monitor it." />}
    </section>
    <section className="panel source-list">
      <div className="panel-head"><div><h2>Historical imports</h2><p>{status?.replay.active ? `${status.replay.remaining} of ${status.replay.total} events remaining` : "Replays preserve recorded event times."}</p></div>
        <label className="select-wrap"><select aria-label="Replay speed" value={speed} onChange={event => setSpeed(Number(event.target.value))}>
          {[1, 5, 10, 25, 100].map(value => <option key={value} value={value}>{value} events/s</option>)}</select><ChevronDown size={14} /></label></div>
      {imports.length ? imports.map(row => <div className="source-row" key={row.id}><FileText size={18} />
        <span><strong>{row.label}</strong><small>{dateTime(row.created)}</small></span>
        <button className="button quiet small" onClick={() => { chooseMode("historical"); explore(); }}>View historical logs</button>
        <button className="button quiet small" disabled={pending || !!status?.replay.active} onClick={() => void perform(async () => {
          await api("/replay", { source_id: row.id, speed }); chooseMode("replay"); setMessage("Replay started.");
        })}><Play size={14} /> Replay</button>
      </div>) : <Empty title="No historical imports" text="Import a log file to analyze or replay it." />}
    </section>
  </>;
}

export function EvaluationView() {
  const { data, error } = useRemote<Evaluation>("/evaluation");
  const ml = data?.ml, rag = data?.rag, system = data?.system;
  return <>
    <PageTitle title="Evaluation" text="Measured model quality, retrieval relevance, and local processing performance." />
    {error && <ErrorLine message={error} />}
    {!data && !error && <Loading />}
    {data && <>
      <section className="panel evaluation-panel">
        <div className="panel-head"><div><h2>Anomaly detection benchmark</h2><p>{ml?.dataset ?? "Held-out log classification"}</p></div></div>
        {ml ? <>
          <div className="padded"><p>{ml.scope}</p><div className="partition-list">{Object.entries(ml.partitions).map(([key, value]) =>
            <span key={key}><strong>{number(value.blocks)}</strong> {key} blocks <small>{value.anomalies} labelled anomalies</small></span>)}</div></div>
          <div className="table-scroll"><table className="eval-table"><thead><tr><th>Model</th><th>Precision</th><th>Recall</th><th>F1</th><th>False-positive rate</th><th>Inference</th></tr></thead>
            <tbody>{Object.entries(ml.models).map(([name, value]) => <tr key={name} className={name === ml.selected_on_validation ? "winner" : ""}>
              <th>{name}{name === ml.selected_on_validation && <small>Selected on validation</small>}</th>
              <td>{percent(value.test.precision)}</td><td>{percent(value.test.recall)}</td><td>{value.test.f1.toFixed(3)}</td>
              <td>{(value.test.false_positive_rate * 100).toFixed(3)}%</td><td>{value.test_inference_ms} ms</td>
            </tr>)}</tbody></table></div>
          <details className="padded result-details"><summary>Held-out confusion matrices and error profiles</summary>
            <div className="matrix-list">{Object.entries(ml.models).map(([name, value]) => <p key={name}><strong>{name}</strong> {JSON.stringify(value.test.confusion_matrix)}</p>)}</div>
            <p className="muted">Rows are actual classes. Columns are predicted classes. Normal precedes anomaly.</p>
            <pre>{JSON.stringify(ml.test_error_profiles, null, 2)}</pre></details>
        </> : <Empty title="Benchmark has not been run" text="Generate the comparison with the evaluation script." />}
      </section>
      <div className="evaluation-grid">
        <section className="panel evaluation-panel">
          <div className="panel-head"><div><h2>Retrieval quality</h2><p>{rag ? `${rag.queries} labelled troubleshooting queries` : "Runbook relevance and ranking"}</p></div></div>
          {rag ? <><div className="table-scroll"><table className="eval-table"><thead><tr><th>Method</th><th>Recall@3</th><th>MRR</th><th>nDCG@3</th></tr></thead>
            <tbody>{Object.entries(rag.retrieval).map(([name, value]) => <tr key={name}><th>{name}</th><td>{value.recall_at_3.toFixed(3)}</td><td>{value.mrr.toFixed(3)}</td><td>{value.ndcg_at_3.toFixed(3)}</td></tr>)}</tbody></table></div>
            {rag.llm && <div className="padded"><h3>Local explanation checks</h3>
              {Object.entries(rag.llm).map(([label, value]) => <p key={label}><strong>{label}</strong> · {value.valid_citations}/{value.cases} valid citations · {value.expected_concept}/{value.cases} expected concept</p>)}</div>}</>
            : <Empty title="No retrieval results" text="Run the local retrieval evaluation to populate this table." />}
        </section>
        <section className="panel evaluation-panel">
          <div className="panel-head"><div><h2>Processing performance</h2><p>Measured on this project's test workload</p></div></div>
          {system ? <dl className="measurements">{Object.entries(system.measurements).map(([key, value]) =>
            <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{number(value)} <small>{system.unit_notes[key]}</small></dd></div>)}</dl>
            : <Empty title="No performance run yet" text="Run the operational benchmark to measure the local pipeline." />}
        </section>
      </div>
    </>}
  </>;
}
