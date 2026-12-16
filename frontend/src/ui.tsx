import { ArrowDownRight, ArrowRight, ChevronRight, FileText, Inbox, LoaderCircle } from "lucide-react";
import { type ReactNode } from "react";
import { type Incident, type LogEvent, clock, dateTime, id, modes } from "./api";

export function ModeTag({ value }: { value: Incident["mode"] }) {
  return <span className={`mode-tag ${value}`}>{modes[value]}</span>;
}

export function Severity({ value }: { value: string }) {
  return <span className={`severity ${value.toLowerCase()}`}><i />{value.toLowerCase()}</span>;
}

export function Empty({ title, text, action }: { title: string; text?: string; action?: ReactNode }) {
  return <div className="empty"><Inbox size={23} /><strong>{title}</strong>{text && <p>{text}</p>}{action}</div>;
}

export function Loading({ text = "Loading" }: { text?: string }) {
  return <div className="loading" role="status"><LoaderCircle size={17} />{text}</div>;
}

export function ErrorLine({ message }: { message: string }) {
  return <p className="error-line" role="alert">{message}</p>;
}

export function IncidentList({ items, open, compact = false }: {
  items: Incident[]; open: (item: number) => void; compact?: boolean;
}) {
  if (!items.length) return <Empty title="No incidents to review" text="Correlated errors and anomalies will appear here." />;
  return <div className="incident-list">
    {items.map(item => <button key={item.id} className="incident-row" onClick={() => open(item.id)}>
      <span className={`incident-mark ${item.severity}`}><ArrowDownRight size={compact ? 15 : 19} /></span>
      <span className="incident-name"><strong>{item.title}</strong>
        <small>{id(item.id)} <span className="inline-dot" /> {item.service} <span className="inline-dot" /> {item.count} signals</small>
      </span>
      <span className="incident-origin"><ModeTag value={item.mode} /></span>
      {!compact && <span className="incident-state">{item.status}</span>}
      <Severity value={item.severity} />
      <time>{dateTime(item.updated)}</time>
      <ChevronRight className="row-chevron" size={16} />
    </button>)}
  </div>;
}

export function LogTable({ events, open }: { events: LogEvent[]; open: (event: LogEvent) => void }) {
  if (!events.length) return <Empty title="No matching logs" text="Adjust the filters or connect a source." />;
  return <div className="table-scroll"><table className="log-table">
    <thead><tr><th>Time</th><th>Level</th><th>Service</th><th>Message</th><th>Finding</th><th><span className="sr-only">Open</span></th></tr></thead>
    <tbody>{events.map(event => <tr key={event.id}>
      <td className="mono" title={dateTime(event.ts)}>{clock(event.ts)}</td><td><Severity value={event.severity} /></td>
      <td className="service-name">{event.service}</td><td className="message-cell">{event.message}</td>
      <td><span className={`finding ${event.verdict.replace(" ", "-")}`}>{event.verdict}</span></td>
      <td><button className="icon-button" aria-label={`Open log E-${event.id}`} onClick={() => open(event)}><ArrowRight size={15} /></button></td>
    </tr>)}</tbody>
  </table></div>;
}

export function Evidence({ event, close }: { event: LogEvent; close: () => void }) {
  return <div className="dialog-shade" onClick={event => { if (event.target === event.currentTarget) close(); }}>
    <div className="evidence-dialog" role="dialog" aria-modal="true" aria-label="Log evidence" tabIndex={-1}
      onKeyDown={event => { if (event.key === "Escape") close(); }}>
      <header><div><FileText size={18} /><strong>Log E-{event.id}</strong></div>
        <button className="button quiet" onClick={close} autoFocus>Close</button></header>
      <div className="evidence-inner">
        <div className="evidence-meta"><Severity value={event.severity} /><ModeTag value={event.mode} /><span>{dateTime(event.ts)}</span><span>{event.service}</span></div>
        <h3>Raw evidence</h3><pre>{event.raw ?? event.message}</pre>
        {event.template && <><h3>Normalized template</h3><pre>{event.template}</pre></>}
        {event.reason && <><h3>Detection</h3><p>{event.reason} {event.score > 0 && `Score ${event.score}.`}</p></>}
        {event.trace && <><h3>Request identifier</h3><pre>{event.trace}</pre></>}
      </div>
    </div>
  </div>;
}
