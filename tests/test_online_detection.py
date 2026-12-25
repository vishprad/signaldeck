from dataclasses import replace

import pytest

from signaldeck.live_features import (
    BUCKET_SECONDS,
    DURATION_SAMPLES,
    FEATURES,
    KEYS_PER_BUCKET,
    Observation,
    RollingContexts,
    RollingHistory,
    contextual_rule,
    observation,
)
from signaldeck.parsing import parse


def test_native_headers_keep_observable_fields():
    yarn = parse("2015-10-19 18:00:00,123 WARN [worker] org.apache.hadoop.Task: Retry scheduled", 0, "fallback")
    assert (yarn.format, yarn.service, yarn.severity, yarn.message) == (
        "log4j", "org.apache.hadoop.Task", "WARN", "Retry scheduled"
    )
    request = "req-118bcee0-b68e-4665-8444-70ceb5cd4cdd"
    nova = parse(f"nova-api.log.1 2017-05-14 19:39:09.660 2931 INFO nova.api [{request} -] status: 200 len: 4 time: 0.045", 0, "fallback")
    assert nova.format == "OpenStack"
    assert nova.trace == request
    assert nova.parameters["status"] == 200
    assert nova.duration == 45
    apache = parse("[Sun Dec 04 04:47:44 2005] [crit] Service unavailable", 0, "httpd")
    assert apache.format == "Apache error log"
    assert apache.severity == "CRITICAL"
    assert parse("Container exited with a non-zero exit code 137", 0, "hadoop").severity == "UNKNOWN"


def test_candidate_features_are_causal_and_context_ids_are_not_features():
    def make(ts, identifier, message="container_001_2 accepted"):
        return observation(parse(
            f'{{"timestamp":{ts},"level":"INFO","request_id":"{identifier}","message":"{message}","route":"/items/183"}}',
            0, "app"), "")
    early = make(80, "request-a")
    current = make(122, "request-a", "container_777_3 accepted")
    future = make(123, "request-a", "database is locked")
    assert early.template == current.template
    assert current.route == "/items/<id>"
    late = RollingHistory()
    late.observe(early)
    late.observe(future)
    before = late.buckets[-1].records
    assert late.observe(current)[0] == 0
    assert late.buckets[-1].records == before

    def context(previous):
        history = RollingHistory()
        history.observe(previous)
        return dict(zip(FEATURES, history.observe(current), strict=True))

    related = context(make(120, "request-a"))
    unrelated = context(make(120, "request-b"))
    assert related["trace_prior_events"] > unrelated["trace_prior_events"] == 0


def tick(ts, *, adverse=False, duration=20, template="request complete", trace=""):
    return Observation(ts, template, "/items", trace, duration, adverse, False, adverse, adverse, False, False)


@pytest.mark.parametrize("rate", [1, 10, 100])
def test_continuous_stream_warms_independently_of_rate_and_detects_burst(rate):
    history = RollingHistory()
    for index in range(55 * rate):
        values = history.observe(tick(index / rate))
        assert not contextual_rule(values)
    assert history.reference_ready
    assert history.older_records >= 20
    if rate >= 10:
        assert sum(bucket.records for bucket in history.buckets) > 256
    flags = [contextual_rule(history.observe(tick(55 + index / rate, adverse=True))) for index in range(8)]
    assert not flags[0]
    assert any(flags[1:])
    assert history.buckets[-1].quarantined


def test_cold_start_and_scheduling_gap_do_not_create_baseline_samples():
    history = RollingHistory()
    assert not history.observe(tick(0))[0]
    assert not history.observe(tick(40))[0]
    for index in range(100):
        history.observe(tick(41 + index / 10))
    assert history.observe(tick(90))[0] == 1
    assert history.observe(tick(120))[0] == 1
    assert history.observe(tick(1100))[0] == 0
    assert len(history.buckets) == 1


def test_normal_high_volume_and_sustained_fault_do_not_poison_reference():
    history = RollingHistory()
    for index in range(550):
        history.observe(tick(index / 10))
    for index in range(800):
        values = history.observe(tick(55 + index / 200))
        assert not contextual_rule(values)
    for index in range(800):
        values = history.observe(tick(60 + index / 10, adverse=True, duration=500))
        if index > 20:
            assert contextual_rule(values)
            assert values[6] >= 6
    assert history.older_signals == 0
    assert history.observe(tick(141))[6] == 0
    assert not contextual_rule(history.observe(tick(142)))


def test_prolonged_monitoring_caps_history_and_high_cardinality():
    history = RollingHistory()
    for second in range(2600):
        history.observe(tick(second))
    assert history.reference_ready
    assert len(history.buckets) <= 900 // BUCKET_SECONDS + 1
    for index in range(1700):
        history.observe(tick(2600 + index / 1000, template=f"unique-{index}", trace=f"trace-{index}"))
    latest = history.buckets[-1]
    assert latest.records == 1700
    assert len(latest.durations) <= DURATION_SAMPLES
    assert all(len(counts) <= KEYS_PER_BUCKET for counts in (
        latest.templates, latest.transitions, latest.trace_events, latest.trace_signals,
    ))


def test_contexts_isolate_sources_and_services_and_evict_inactive_services():
    contexts = RollingContexts(limit=3)
    event = parse("INFO first: served", 0, "fallback")
    for second in range(55):
        contexts.observe("source-a", replace(event, ts=second), "")
    assert contexts.observe("source-a", replace(event, ts=56), "")[0]
    assert not contexts.observe("source-b", replace(event, ts=56), "")[0]
    assert not contexts.observe("source-a", replace(event, service="second", ts=56), "")[0]
    contexts.observe("source-c", replace(event, ts=56), "")
    assert len(contexts.histories) == 3
    assert not contexts.observe("source-a", replace(event, ts=57), "")[0]


def test_watcher_observer_reuses_parsed_records_after_commit(tmp_path):
    from signaldeck.ingestion import tail
    from signaldeck.store import Store

    batches = []

    def observe(source, events):
        persisted = store.rows("SELECT message FROM events WHERE source=? ORDER BY id", (source,))
        assert [row["message"] for row in persisted] == [event.message for event, _, _ in events]
        batches.append(events)

    store = Store(tmp_path / "live.db", observe_batch=observe)
    log = tmp_path / "log"
    log.write_text("INFO api: ready\nERROR api: connection refused\n")
    source = store.source(log, "live", "api")
    assert tail(store, source, log) == 2
    assert tail(store, source, log) == 0
    assert len(batches) == 1
    assert [verdict for _, _, verdict in batches[0]] == ["normal", "known error"]


def test_live_rolling_verdicts_reach_storage_and_incidents(tmp_path, monkeypatch):
    from signaldeck.app import create_app
    from signaldeck.ingestion import tail

    monkeypatch.setenv("SIGNALDECK_LIVE_DETECTOR", "rolling")
    app = create_app(tmp_path / "rolling")
    legacy_dir = tmp_path / "legacy"
    monkeypatch.setenv("SIGNALDECK_LIVE_DETECTOR", "baseline")
    legacy = create_app(legacy_dir)
    log = tmp_path / "events.jsonl"
    import json
    with log.open("w") as stream:
        for index in range(610):
            warning = index >= 550
            stream.write(json.dumps({
                "timestamp": 1_780_000_000 + index / 10, "service": "proxy",
                "level": "WARN" if warning else "INFO", "status": 502 if warning else 200,
                "message": "connection refused" if warning else "response sent",
            }) + "\n")
    for subject in (app, legacy):
        store = subject.state.store
        source = store.source(log, "live", "Proxy")
        assert tail(store, source, log) == 610
    current = app.state.store.rows("SELECT message,parameters FROM events WHERE verdict='anomaly'")
    assert current
    assert all(row["message"] == "connection refused" for row in current)
    assert all(json.loads(row["parameters"])["legacy_verdict"] == "diagnostic" for row in current)
    assert app.state.store.rows("SELECT count(*) AS total FROM incident_events")[0]["total"] == len(current)
    assert not legacy.state.store.rows("SELECT id FROM events WHERE verdict='anomaly'")


def test_rolling_history_resets_after_rolled_back_batch(tmp_path, monkeypatch):
    from signaldeck import store as store_module

    database = store_module.Store(tmp_path / "rollback.db", rolling_live=True)
    source = database.source(tmp_path / "service.log", "live", "Service")
    healthy = parse("INFO api: ready", 0, "test")
    failure = parse("ERROR api: connection refused", 0, "test")
    assert database.ingest(source, [("earlier", healthy)]) == 1

    def fail(*args):
        raise RuntimeError("abort transaction")

    with monkeypatch.context() as scope:
        scope.setattr(store_module, "correlate", fail)
        with pytest.raises(RuntimeError, match="abort transaction"):
            database.ingest(source, [("failed", failure)])
    assert len(database.rows("SELECT id FROM events")) == 1
    assert not database.live_contexts.histories
    assert database.ingest(source, [("failed", failure), ("failed", failure)]) == 1
    assert sum(row.records for row in next(iter(database.live_contexts.histories.values())).buckets) == 1
