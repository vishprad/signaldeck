import { ArrowLeft, ArrowRight, ChevronDown, Search } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { type LogEvent, type Mode, dateTime, params } from "../api";
import { PageTitle } from "../components/PageTitle";
import { ErrorLine, EvidenceContent, Loading, LogTable } from "../components/ui";
import { LOG_PAGE_SIZE, findings, logLevels } from "../constants";
import { useRemote } from "../hooks/useRemote";

export function Explorer({ mode, revision, selectedService, range, clearRange }: {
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
    mode, start: range?.start, end: range?.end, service, q: query, severity, verdict, limit: LOG_PAGE_SIZE, before: pages.at(-1),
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
          <option value="">All levels</option>{logLevels.map(level => <option key={level}>{level}</option>)}
        </select><ChevronDown size={14} /></label>
        <label className="select-wrap"><select aria-label="Detection finding" value={verdict} onChange={event => { setVerdict(event.target.value); setPages([]); }}>
          <option value="">All findings</option>{findings.map(value => <option key={value}>{value}</option>)}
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
            <button className="button quiet small" disabled={data.length < LOG_PAGE_SIZE} onClick={() => {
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
