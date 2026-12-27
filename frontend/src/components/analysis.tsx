import { ExternalLink } from "lucide-react";
import { type Analysis, type Citation, type Match, id, modes, percent } from "../api";
import { Empty } from "./ui";

/** Shared by the incident investigation and the assistant. */
export function Citations({ items, method }: { items: Citation[]; method?: string }) {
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

export function AnalysisBody({ analysis }: { analysis: Analysis }) {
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

export function SimilarList({ items, open }: { items: Match[]; open: (value: number) => void }) {
  if (!items.length) return <Empty title="No earlier matches" />;
  return <div className="similar-list">{items.map(item => <button key={item.id} onClick={() => open(item.id)}>
    <div><strong>{item.title}</strong><span>{percent(item.similarity)} similarity</span></div>
    <p>{item.sample}</p><small>{id(item.id)} / {modes[item.mode]} / {item.method}</small>
  </button>)}</div>;
}
