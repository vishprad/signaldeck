import { Send } from "lucide-react";
import { useState } from "react";
import { type AssistantResponse, type Mode, api, id, modes } from "../api";
import { AnalysisBody, Citations, SimilarList } from "../components/analysis";
import { PageTitle } from "../components/PageTitle";
import { Empty, ErrorLine, Loading } from "../components/ui";
import { useAction } from "../hooks/useAction";

const suggestions = [
  "Show me database errors from the last 30 minutes.",
  "Which service generated the most errors?",
  "How many authentication failures occurred?",
];

const incidentSuggestions = [
  "What happened and what should I check first?",
  "What happened immediately before this incident?",
  "Have we encountered a similar problem previously?",
];

export function Assistant({ mode, incident, seeded, clearIncident, openIncident }: {
  mode: Mode; incident: number | null; seeded: string; clearIncident: () => void; openIncident: (id: number) => void;
}) {
  const [question, setQuestion] = useState(seeded);
  const [response, setResponse] = useState<AssistantResponse | null>(null);
  const [submitted, setSubmitted] = useState("");
  const { run, pending, error } = useAction();
  const loading = !!pending;

  async function ask(text: string) {
    if (!text.trim() || loading) return;
    setResponse(null); setSubmitted(text.trim());
    await run("ask", async () => {
      setResponse(await api<AssistantResponse>("/assistant", { question: text, incident_id: incident, mode }));
      setQuestion("");
    });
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
            <div className="suggestions">{(incident ? incidentSuggestions : suggestions).map(text => <button key={text} onClick={() => ask(text)}>{text}</button>)}</div>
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
