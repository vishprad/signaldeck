import { ChevronDown, Play } from "lucide-react";
import { type FormEvent, useState } from "react";
import { type SignalCoverage, type Source, type Status, type Mode, api, dateTime, number } from "../api";
import { PageTitle } from "../components/PageTitle";
import { Empty, ErrorLine, Loading } from "../components/ui";
import { replaySpeeds, signalNames } from "../constants";
import { useAction } from "../hooks/useAction";
import { useRemote } from "../hooks/useRemote";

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
  const [message, setMessage] = useState("");
  const action = useAction();
  const pending = !!action.pending;
  const error = action.error;
  const live = result.data?.filter(row => row.mode === "live") ?? [];
  const imports = result.data?.filter(row => row.mode === "historical") ?? [];

  function perform(task: () => Promise<void>) {
    setMessage("");
    return action.run("source", async () => { await task(); refresh(); });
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
              {replaySpeeds.map(value => <option key={value} value={value}>{value} events/s</option>)}</select><ChevronDown size={14} /></label></div>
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
      {status?.public_demo ? <section className="panel connect-panel">
        <div className="panel-head"><h2>Connect data</h2></div>
        <div className="padded demo-note">
          <p>Adding log files and imports is turned off in this public demo, because it would read files on the server.</p>
          <p>To watch your own logs, run SignalDeck on your computer with <code>./run.sh</code>.</p>
          <a className="text-link" href="https://github.com/vishprad/signaldeck" target="_blank" rel="noreferrer">Get SignalDeck on GitHub</a>
        </div>
      </section> : <section className="panel connect-panel">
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
      </section>}
    </div>
  </>;
}
