import { ArrowRight, ChevronDown } from "lucide-react";
import { type CSSProperties, useState } from "react";
import { type Dashboard, type Mode, type Status, api, number, percent } from "../api";
import { PageTitle } from "../components/PageTitle";
import { SignalChart } from "../components/SignalChart";
import { Empty, ErrorLine, IncidentList } from "../components/ui";
import { fallbackScenarios, timeWindows } from "../constants";
import { useAction } from "../hooks/useAction";
import type { Page } from "../routes";

/** One plain sentence in place of a row of number tiles: what needs attention, then the volume behind it. */
export function overviewSummary(data: Pick<Dashboard, "events" | "errors" | "anomalies" | "open_incidents">, windowLabel: string) {
  const incidents = data.open_incidents === 0 ? "No open incidents."
    : `${number(data.open_incidents)} ${data.open_incidents === 1 ? "incident needs" : "incidents need"} attention.`;
  const window = windowLabel.toLowerCase();
  if (!data.events) return { incidents, activity: `No events in the ${window}.` };
  const anomalies = data.anomalies ? ` ${number(data.anomalies)} flagged as unusual.` : "";
  const errors = data.errors ? `${percent(data.errors / data.events)} of them errors` : "no errors";
  return { incidents, activity: `${number(data.events)} events in the ${window}, ${errors}.${anomalies}` };
}

export function Overview({ data, error, minutes, setMinutes, status, refresh, changeMode, openLogs, openIncident, go }: {
  data: Dashboard | null; error: string; minutes: number; setMinutes: (n: number) => void; status: Status | null;
  refresh: () => void; changeMode: (mode: Mode) => void;
  openLogs: (service: string, range: { start: number; end?: number } | null) => void;
  openIncident: (id: number) => void; go: (page: Page) => void;
}) {
  const windowLabel = timeWindows.find(window => window.minutes === minutes)?.label ?? `Last ${minutes} minutes`;
  const summary = data && overviewSummary(data, windowLabel);
  const peak = Math.max(1, ...(data?.services.map(item => item.logs) ?? []));
  return <>
    <div className="page-heading">
      <PageTitle title="Operations overview" />
      <label className="select-wrap window-select"><select aria-label="Time window" value={minutes} onChange={event => setMinutes(Number(event.target.value))}>
        {timeWindows.map(window => <option key={window.minutes} value={window.minutes}>{window.label}</option>)}
      </select><ChevronDown size={14} /></label>
    </div>
    {error && <ErrorLine message={error} />}
    <p className="overview-summary" aria-live="polite">
      {summary ? <><strong>{summary.incidents}</strong> {summary.activity}</> : "Loading activity…"}
    </p>
    <DemoBar status={status} refresh={refresh} changeMode={changeMode} />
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
      <section className="panel incident-panel"><div className="panel-head"><h2>Recent incidents</h2>
        <button className="button quiet small" onClick={() => go("incidents")}>View all</button></div>
        <IncidentList items={data?.incidents.slice(0, 8) ?? []} open={openIncident} compact />
      </section>
    </div>
  </>;
}

function DemoBar({ status, refresh, changeMode }: { status: Status | null; refresh: () => void; changeMode: (mode: Mode) => void }) {
  const [scenario, setScenario] = useState("database");
  const [result, setResult] = useState("");
  const { run, pending, error } = useAction();
  const enabled = status?.demo.active ?? false;

  function control(action: string) {
    setResult("");
    return run(action, async () => {
      await api("/demo", { action, scenario: action === "trigger" ? scenario : "" });
      if (action === "start" || action === "reset") changeMode("demo");
      if (action === "trigger") setResult(`${status?.demo.scenarios[scenario]} queued.`);
      refresh();
    });
  }

  return <section className="demo-bar" aria-label="Demo traffic">
    <h2>Demo traffic</h2>
    <span className={`state ${enabled ? "positive" : ""}`}>{enabled ? "Running" : "Idle"}</span>
    {enabled && <label className="select-wrap"><select aria-label="Failure scenario" value={scenario} onChange={event => setScenario(event.target.value)}>
      {Object.entries(status?.demo.scenarios ?? fallbackScenarios).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select><ChevronDown size={14} /></label>}
    <div className="demo-actions">
      {!enabled ? <button className="button primary" disabled={!!pending || !status} onClick={() => control("start")}>{pending ? "Starting…" : "Start demo"}</button>
        : <><button className="button primary" disabled={!!pending} onClick={() => control("trigger")}>Run scenario</button>
          <button className="button quiet" disabled={!!pending} onClick={() => control("stop")}>Stop</button>
          <button className="button quiet" disabled={!!pending} onClick={() => control("reset")}>Reset</button></>}
    </div>
    {result && <span className="demo-result" role="status">{result}</span>}
    {error && <div className="demo-error"><ErrorLine message={error} /></div>}
  </section>;
}
