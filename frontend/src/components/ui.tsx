import { ChevronRight, LoaderCircle } from "lucide-react";
import { type ReactNode, useEffect, useRef } from "react";
import { type Incident, type LogEvent, clock, dateTime, id, modes } from "../api";

export function ModeTag({ value }: { value: Incident["mode"] }) {
  return <span className={`mode-tag ${value}`}>{modes[value]}</span>;
}

export function Severity({ value }: { value: string }) {
  return <span className={`severity ${value.toLowerCase()}`}>{value.toLowerCase()}</span>;
}

export function Empty({ title, text, action }: { title: string; text?: string; action?: ReactNode }) {
  return <div className="empty"><strong>{title}</strong>{text && <p>{text}</p>}{action}</div>;
}

export function Loading({ text = "Loading" }: { text?: string }) {
  return <div className="loading" role="status"><LoaderCircle size={17} />{text}</div>;
}

export function ErrorLine({ message }: { message: string }) {
  return <p className="error-line" role="alert">{message}</p>;
}

export function IncidentList({ items, open, compact = false, selected }: {
  items: Incident[]; open: (item: number) => void; compact?: boolean; selected?: number | null;
}) {
  if (!items.length) return <Empty title="No incidents to review" />;
  if (compact) return <div className="incident-list">
    {items.map(item => <button key={item.id} className="incident-row" aria-current={selected === item.id ? "true" : undefined} onClick={() => open(item.id)}>
      <span className={`incident-edge ${item.severity}`} aria-hidden="true" />
      <span className="incident-name"><strong>{item.title}</strong>
        <small>{id(item.id)} <span>{item.service}</span> <span>{item.count} signals</span></small>
      </span>
      <Severity value={item.severity} />
    </button>)}
  </div>;
  return <div className="table-scroll"><table className="incident-table">
    <thead><tr><th>Incident</th><th>Service</th><th>Severity</th><th>Status</th><th>Mode</th><th>Signals</th><th>Updated</th></tr></thead>
    <tbody>{items.map(item => <tr key={item.id}>
      <td><button className="text-link incident-link" onClick={() => open(item.id)} aria-label={`${item.title}, ${item.service}, ${item.count} signals`}>
        <small className="mono">{id(item.id)}</small>{item.title}</button></td>
      <td>{item.service}</td><td><Severity value={item.severity} /></td><td className="incident-state">{item.status}</td>
      <td><ModeTag value={item.mode} /></td><td className="mono">{item.count}</td><td className="mono">{dateTime(item.updated)}</td>
    </tr>)}</tbody>
  </table></div>;
}

export function LogTable({ events, open, selected }: { events: LogEvent[]; open: (event: LogEvent) => void; selected?: number }) {
  if (!events.length) return <Empty title="No matching logs" text="Adjust the filters or connect a source." />;
  return <div className="table-scroll"><table className="log-table">
    <thead><tr><th>Time</th><th>Level</th><th>Service</th><th>Message</th><th>Finding</th><th><span className="sr-only">Open</span></th></tr></thead>
    <tbody>{events.map(event => <tr key={event.id} className={selected === event.id ? "active-row" : undefined}>
      <td className="mono" title={dateTime(event.ts)}>{clock(event.ts)}</td><td><Severity value={event.severity} /></td>
      <td className="service-name" title={event.service}>{event.service}</td><td className="message-cell">
        <small className="mobile-log-meta">{event.service} · {clock(event.ts)}</small>
        <span title={event.message}>{event.message}</span></td>
      <td><span className={`finding ${event.verdict.replace(" ", "-")}`}>{event.verdict}</span></td>
      <td><button className="icon-button" aria-label={`Open log E-${event.id}`} onClick={() => open(event)}><ChevronRight size={15} /></button></td>
    </tr>)}</tbody>
  </table></div>;
}

export function Evidence({ event, close }: { event: LogEvent; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const panel = dialog.current;
    const trigger = document.activeElement;
    panel?.showModal();
    return () => {
      panel?.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus();
    };
  }, []);
  return <dialog className="evidence-dialog" ref={dialog} aria-label="Log evidence"
      onCancel={event => { event.preventDefault(); close(); }}
      onClick={event => {
        const rect = event.currentTarget.getBoundingClientRect();
        if (event.target === event.currentTarget && (
          event.clientX < rect.left || event.clientX > rect.right ||
          event.clientY < rect.top || event.clientY > rect.bottom
        )) close();
      }}>
      <header><strong>Log E-{event.id}</strong><button className="button quiet" onClick={close}>Close</button></header>
      <EvidenceContent event={event} />
  </dialog>;
}

export function EvidenceContent({ event }: { event: LogEvent }) {
  return <div className="evidence-inner">
    <dl className="evidence-meta">
      <div><dt>Level</dt><dd><Severity value={event.severity} /></dd></div>
      <div><dt>Time</dt><dd>{dateTime(event.ts)}</dd></div>
      <div><dt>Service</dt><dd>{event.service}</dd></div>
      <div><dt>Mode</dt><dd><ModeTag value={event.mode} /></dd></div>
    </dl>
    <h3>Raw evidence</h3><pre>{event.raw ?? event.message}</pre>
    {event.reason && <section className="evidence-finding"><h3>Detection</h3>
      <p>{event.reason} {event.score > 0 && `Score ${event.score}.`}</p></section>}
    {event.template && <details className="result-details"><summary>Normalized template</summary><pre>{event.template}</pre></details>}
    {event.trace && <details className="result-details"><summary>Request identifier</summary><pre>{event.trace}</pre></details>}
  </div>;
}
