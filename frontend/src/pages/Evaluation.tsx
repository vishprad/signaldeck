import { useState } from "react";
import { PageTitle } from "../components/PageTitle";
import { useRemote } from "../hooks/useRemote";
import { type Evaluation, number, percent } from "../api";
import { Empty, ErrorLine, Loading } from "../components/ui";

const sections = ["Detection", "Benchmarks", "Retrieval & AI", "System"] as const;

function SectionTitle({ title, note }: { title: string; note?: string }) {
  return <div className="panel-head"><h2>{title}</h2>{note && <span className="muted">{note}</span>}</div>;
}

export function EvaluationView() {
  const { data, error } = useRemote<Evaluation>("/evaluation");
  const [active, setActive] = useState<(typeof sections)[number]>("Detection");
  return <>
    <div className="page-heading"><PageTitle title="Evaluation" /></div>
    <nav className="section-nav evaluation-nav" aria-label="Evaluation sections">
      {sections.map(section => <button key={section} aria-pressed={active === section} onClick={() => setActive(section)}>{section}</button>)}
    </nav>
    {error && <ErrorLine message={error} />}
    {!data && !error && <Loading />}
    {data && <div className="evaluation-body">
      {active === "Detection" && <><AdaptiveDetection data={data.adaptive_detection} holdout={data.fresh_holdout} /><Detection data={data.live} /></>}
      {active === "Benchmarks" && <Benchmarks ml={data.ml} jobs={data.job_models} />}
      {active === "Retrieval & AI" && <Retrieval rag={data.rag} investigation={data.investigation} />}
      {active === "System" && <System data={data.system} />}
    </div>}
  </>;
}

const arms = [["baseline", "Legacy baseline"], ["rolling", "Rolling"], ["adaptive", "Adaptive (default)"]] as const;

function AdaptiveDetection({ data, holdout }: { data: Evaluation["adaptive_detection"]; holdout: Evaluation["fresh_holdout"] }) {
  if (!data) return null;
  const rate = (value: number | null) => value === null ? "—" : percent(value);
  return <section className="panel">
    <SectionTitle title="Live detector comparison" note="Independent-validation capture, development evidence" />
    <div className="table-scroll"><table className="eval-table">
      <thead><tr><th>Detector</th><th>Failures found</th><th>False positives</th><th>Episodes</th><th>Fresh holdout found</th><th>Holdout false positives</th><th>Events/s</th></tr></thead>
      <tbody>{arms.map(([key, label]) => {
        const run = data.independent_capture[key];
        const fresh = holdout?.arms[key].aggregate;
        return <tr key={key} className={key === "adaptive" ? "winner" : ""}><th>{label}</th>
          <td>{run.incident.true_positives} / {run.incident.true_positives + run.incident.misses} <small>{rate(run.incident.recall)}</small></td>
          <td>{run.incident.false_positives}</td><td>{run.episodes_linked_to_incidents} / {run.failure_episodes}</td>
          <td>{fresh ? `${fresh.true_positives} / ${fresh.true_positives + fresh.misses}` : "—"}</td>
          <td>{fresh ? fresh.false_positives : "—"}</td>
          <td className="mono">{number(Math.round(data.resources[key].events_per_second))}</td></tr>;
      })}</tbody>
    </table></div>
    <details className="result-details evaluation-disclosure"><summary>Promotion checks</summary>
      <ul>{Object.entries(data.promotion.checks).map(([check, passed]) => <li key={check}>{passed ? "Passed" : "Failed"}: {check}</li>)}</ul>
      <p>The fresh holdout ran once after the detector was frozen. Its 44 labelled compression regressions did not change duration, so no arm could detect them. See docs/ADAPTIVE_DETECTION.md.</p>
    </details>
  </section>;
}

function Detection({ data }: { data: Evaluation["live"] }) {
  if (!data) return <Empty title="No live detection results" />;
  const cases = [
    ["Controlled stream", data.controlled.statistical_anomaly],
    ["Hadoop fault-injection jobs", data.hadoop?.any_observed_signal],
    ["OpenStack fault instances", data.openstack?.any_observed_signal],
  ] as const;
  const signals = [
    ["Source-declared errors", data.controlled.declared_error],
    ["Statistical anomalies", data.controlled.statistical_anomaly],
    ["Hadoop job · declared error", data.hadoop?.declared_error_signals],
    ["Hadoop job · statistical anomaly", data.hadoop?.statistical_signals],
    ["Hadoop job · diagnostic message", data.hadoop?.diagnostic_signals],
    ["Hadoop job · any signal", data.hadoop?.any_observed_signal],
    ["OpenStack instance · any signal", data.openstack?.any_observed_signal],
  ] as const;
  return <>
    <section className="panel">
      <SectionTitle title="Detection coverage" note="Labelled cases with a signal" />
      <div className="coverage-chart">{cases.map(([label, count]) => {
        if (!count) return null;
        const total = count.true_positives + count.misses;
        return <div className="coverage-row" key={label}>
          <span>{label}</span><div className="coverage-track" aria-hidden="true"><i style={{ width: percent(total ? count.true_positives / total : 0) }} /></div>
          <strong className="mono">{count.true_positives} / {total}</strong>
        </div>;
      })}</div>
    </section>
    <section className="panel">
      <SectionTitle title="Live detection and grouping" note={`${number(data.controlled.events)} controlled events`} />
      <div className="table-scroll"><table className="eval-table"><thead><tr><th>Signal</th><th>Correct flags</th><th>False positives</th><th>Misses</th></tr></thead>
        <tbody>{signals.map(([label, counts]) => counts && <tr key={label}><th>{label}</th>
          <td>{counts.true_positives}</td><td>{counts.false_positives}</td><td>{counts.misses}</td></tr>)}</tbody>
      </table></div>
      <details className="result-details evaluation-disclosure"><summary>Grouping checks and data scope</summary>
        <div className="table-scroll"><table className="eval-table">
          <thead><tr><th>Workload</th><th>Wrong merges</th><th>Wrong splits</th><th>Unlinked</th></tr></thead>
          <tbody>{Object.entries({ Controlled: data.controlled, Mixed: data.mixed_incidents }).map(([label, values]) =>
            values && <tr key={label}><th>{label}</th><td>{values.incorrect_merges_pairs}</td>
              <td>{values.incorrect_splits_pairs}</td><td>{values.unlinked_expected_events}</td></tr>)}</tbody>
        </table></div>
        <p>{data.controlled.cross_source_merge_pairs} wrongly merged pairs across registered sources.</p>
        {data.hadoop?.jobs && <p>Hadoop development data contains {data.hadoop.externally_labelled_fault_runs} fault-injection runs across {data.hadoop.jobs} jobs.
          {data.hadoop.fault_run_observability && ` ${data.hadoop.fault_run_observability.matching_succeeded_history_filename} have a matching SUCCEEDED history filename.`}</p>}
        {data.openstack?.instances && <p>The independent OpenStack check contains {data.openstack.labelled_fault_instances} labelled fault instances across {number(data.openstack.instances)} instances.</p>}
      </details>
    </section>
  </>;
}

function Benchmarks({ ml, jobs }: { ml: Evaluation["ml"]; jobs: Evaluation["job_models"] }) {
  return <>
    <section className="panel">
      <SectionTitle title="Anomaly detection benchmark" note={ml?.dataset} />
      {ml ? <>
        <p className="scope-note">{ml.scope}</p>
        <div className="table-scroll"><table className="eval-table"><thead><tr><th>Model</th><th>Precision</th><th>Recall</th><th>F1</th><th>False-positive rate</th><th>Inference</th></tr></thead>
          <tbody>{Object.entries(ml.models).map(([name, value]) => <tr key={name} className={name === ml.selected_on_validation ? "winner" : ""}>
            <th>{name}{name === ml.selected_on_validation && <small>Selected on validation</small>}</th>
            <td>{percent(value.test.precision)}</td><td>{percent(value.test.recall)}</td><td>{value.test.f1.toFixed(3)}</td>
            <td>{(value.test.false_positive_rate * 100).toFixed(3)}%</td><td>{value.test_inference_ms} ms</td></tr>)}</tbody>
        </table></div>
        <details className="result-details evaluation-disclosure"><summary>Split methodology and leakage checks</summary>
          {ml.split_method && <p>{ml.split_method}</p>}
          {ml.pre_hash_overlap && <p>Original split overlap was {number(ml.pre_hash_overlap.original.full.test_blocks_sharing_signature)} test blocks sharing a feature signature with training or validation.
            Strict split overlap is {number(ml.pre_hash_overlap.strict.full.test_blocks_sharing_signature)}.
            {ml.original_split && ` Original selected model test F1 was ${ml.original_split.models[ml.original_split.selected_on_validation].test.f1.toFixed(3)}.`}</p>}
          <dl className="partition-list">{Object.entries(ml.partitions).map(([key, value]) =>
            <div key={key}><dt>{key}</dt><dd>{number(value.blocks)} blocks <small>{value.anomalies} labelled anomalies</small></dd></div>)}</dl>
        </details>
        <details className="result-details evaluation-disclosure"><summary>Confusion matrices and error profiles</summary>
          <p>Rows are actual classes. Columns are predicted classes. Normal precedes anomaly.</p>
          <dl className="matrix-list">{Object.entries(ml.models).map(([name, value]) =>
            <div key={name}><dt>{name}</dt><dd className="mono">{JSON.stringify(value.test.confusion_matrix)}</dd></div>)}</dl>
          <pre>{JSON.stringify(ml.test_error_profiles, null, 2)}</pre>
        </details>
      </> : <Empty title="Benchmark has not been run" />}
    </section>
    {jobs && <section className="panel">
      <SectionTitle title="Hadoop job-model comparison" note={`${jobs.jobs} jobs / ${jobs.campaigns} campaign folds`} />
      <p className="scope-note">{jobs.scope}</p>
      <div className="table-scroll"><table className="eval-table">
        <thead><tr><th>Method</th><th>Correct flags</th><th>False positives</th><th>Misses</th><th>F1</th></tr></thead>
        <tbody>{Object.entries(jobs.models).map(([name, counts]) => <tr key={name}><th>{name}</th>
          <td>{counts.true_positives}</td><td>{counts.false_positives}</td><td>{counts.misses}</td><td>{counts.f1?.toFixed(3) ?? "—"}</td></tr>)}</tbody>
      </table></div>
    </section>}
  </>;
}

function Retrieval({ rag, investigation }: { rag: Evaluation["rag"]; investigation: Evaluation["investigation"] }) {
  return <>
    {investigation && <section className="panel">
      <SectionTitle title="Investigation checks" />
      <p className="scope-note">{investigation.queries.correct}/{investigation.queries.cases} answers correct
        {" / "}{investigation.similarity.top_one}/{investigation.similarity.cases} first-ranked historical matches</p>
      <div className="table-scroll"><table className="eval-table">
        <thead><tr><th>Case set</th><th>Explanation</th><th>Exact evidence</th><th>Supported cause</th><th>Applicable check</th><th>Irrelevant check</th></tr></thead>
        <tbody>{Object.entries({ Development: investigation.explanations, Fresh: investigation.fresh_explanations ?? {} })
          .flatMap(([set, results]) => Object.entries(results).map(([label, run]) => <tr key={set + label}>
            <th>{set}</th><td>{label}</td><td>{run.factual_quotes}/{run.cases}</td><td>{run.cause_supported}/{run.cases}</td>
            <td>{run.check_correct}/{run.cases}</td><td>{run.irrelevant_check}/{run.cases}</td></tr>))}</tbody>
      </table></div>
      <details className="result-details evaluation-disclosure"><summary>Evaluation scope</summary>
        <p>These checks use authored incident and retrieval cases. Production relevance and causal accuracy remain unmeasured.</p>
        {investigation.fresh_cause_agreement && <p>{investigation.fresh_cause_agreement.identical_hypotheses}/{investigation.fresh_cause_agreement.cases} fresh cases had identical hypotheses with and without retrieval.</p>}
      </details>
    </section>}
    <div className="evaluation-grid">
      {investigation && <section className="panel">
        <SectionTitle title="Runbook search" />
        <div className="table-scroll"><table className="eval-table">
          <thead><tr><th>Method</th><th>Top one</th><th>Top three</th><th>MRR</th></tr></thead>
          <tbody>{Object.entries(investigation.retrieval).map(([label, run]) => <tr key={label}><th>{label}</th>
            <td>{run.top_one}/{run.cases}</td><td>{run.top_three}/{run.cases}</td><td>{run.mean_reciprocal_rank.toFixed(3)}</td></tr>)}</tbody>
        </table></div>
      </section>}
      <section className="panel">
        <SectionTitle title="Retrieval development set" note={rag ? `${rag.queries} queries` : undefined} />
        {rag ? <div className="table-scroll"><table className="eval-table"><thead><tr><th>Method</th><th>Recall@3</th><th>MRR</th><th>nDCG@3</th></tr></thead>
          <tbody>{Object.entries(rag.retrieval).map(([name, value]) => <tr key={name}><th>{name}</th>
            <td>{value.recall_at_3.toFixed(3)}</td><td>{value.mrr.toFixed(3)}</td><td>{value.ndcg_at_3.toFixed(3)}</td></tr>)}</tbody></table></div>
          : <Empty title="No retrieval results" />}
        {rag?.llm && <details className="result-details evaluation-disclosure"><summary>Local explanation checks</summary>
          {rag.scope && <p>{rag.scope}</p>}
          <div className="table-scroll"><table className="eval-table">
            <thead><tr><th>Method</th><th>Returned</th><th>Valid citations</th><th>Expected concept</th></tr></thead>
            <tbody>{Object.entries(rag.llm).map(([name, run]) => <tr key={name}><th>{name}</th>
              <td>{run.returned}/{run.cases}</td><td>{run.valid_citations}/{run.cases}</td><td>{run.expected_concept}/{run.cases}</td></tr>)}</tbody>
          </table></div>
          {rag.llm_scope && <p>{rag.llm_scope}</p>}
        </details>}
      </section>
    </div>
  </>;
}

function System({ data }: { data: Evaluation["system"] }) {
  if (!data) return <Empty title="No system measurements" />;
  const primaryKeys = ["events_per_second", "append_to_api_median", "sustained_batch_visibility_p95", "recovery_unique_records"];
  const values = Object.entries(data.measurements);
  const extended = values.filter(([key]) => key.startsWith("extended_"));
  function measurements(rows: [string, number][], strip = false) {
    return <div className="table-scroll"><table className="eval-table"><thead><tr><th>Measurement</th><th>Value</th></tr></thead>
      <tbody>{rows.map(([key, value]) => <tr key={key}><th>{(strip ? key.replace(/^extended_/, "") : key).replaceAll("_", " ")}</th>
        <td>{number(value)} <small>{data?.unit_notes[key]}</small></td></tr>)}</tbody>
    </table></div>;
  }
  return <>
    <section className="panel">
      <SectionTitle title="Processing performance" note="Local test workload" />
      {measurements(primaryKeys.filter(key => key in data.measurements).map(key => [key, data.measurements[key]]))}
      <details className="result-details evaluation-disclosure"><summary>All measurements</summary>
        {measurements(values.filter(([key]) => !key.startsWith("extended_") && !primaryKeys.includes(key)))}
      </details>
      {(data.workload || !!data.limitations?.length) && <details className="result-details evaluation-disclosure"><summary>Workload and limitations</summary>
        {data.workload && <p>{data.workload}</p>}
        {data.limitations?.map(note => <p key={note}>{note}</p>)}
      </details>}
    </section>
    {!!extended.length && <section className="panel"><SectionTitle title="Extended stream and recovery" />{measurements(extended, true)}</section>}
  </>;
}
