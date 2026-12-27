# SignalDeck

SignalDeck watches local application logs, correlates errors and anomalies into incidents, and supports investigation with original events, similar incidents, and cited runbooks. The application runs on your Mac with a React interface, a Python service, and a local SQLite database.

![SignalDeck demo: traffic starts, a database failure becomes an incident, and the assistant explains it with cited log evidence](docs/screenshots/demo.gif)

| | Light | Dark |
|---|---|---|
| Overview | ![Overview, light theme](docs/screenshots/overview-light.png) | ![Overview, dark theme](docs/screenshots/overview-dark.png) |
| Incident | ![Incident investigation, light theme](docs/screenshots/incident-light.png) | ![Incident investigation, dark theme](docs/screenshots/incident-dark.png) |
| Assistant | ![Troubleshooting assistant, light theme](docs/screenshots/assistant-light.png) | ![Troubleshooting assistant, dark theme](docs/screenshots/assistant-dark.png) |

## Run locally

From the project folder in Terminal, run:

```bash
./run.sh
```

Open [SignalDeck](http://127.0.0.1:8123). Start-up installs Python and Node dependencies the first time. The verified environment is an Apple M4 MacBook Air with 16 GiB RAM, Python 3.13 and Node.js 24. SignalDeck binds to the loopback interface and keeps its data in the git-ignored `.local/` folder by default.

Ollama, Llama 3.2, and MiniLM are already available on the development Mac. For a fresh machine with Ollama installed, fetch the models once:

```bash
ollama pull llama3.2:latest
ollama pull all-minilm:latest
```

The core monitor and demo run without either model. BM25 provides document retrieval when MiniLM is unavailable. The local model is called when an incident explanation needs evidence selection. Common log queries execute parameterized SQLite reads directly.

To use another local data directory or compatible installed Llama tag, set environment variables before launch:

```bash
SIGNALDECK_PORT=8123 SIGNALDECK_DATA=.local/workspace \
  SIGNALDECK_MODEL=llama3.2:latest SIGNALDECK_EMBED_MODEL=all-minilm:latest ./run.sh
```

Live sources use the adaptive detector. To roll back to the previous rolling detector or to legacy statistics only:

```bash
SIGNALDECK_LIVE_DETECTOR=rolling ./run.sh
```

```bash
SIGNALDECK_LIVE_DETECTOR=baseline ./run.sh
```

Logs that include fields such as `exit_code`, `bytes`, `release` or `expected_version` let the detector see failures that plain text hides. See [Structured telemetry](docs/TELEMETRY.md).

## Try the demo

1. Open **Overview** and select **Start demo**. The order service runs real SQLite reads and writes JSON Lines to a local file. The same tailer that handles live sources reads the demo file.
2. Let normal traffic arrive. Select **Database connection failure** and run the scenario. The service deliberately attempts to open an absent file in read-only mode. Its database, orders, and gateway signals should correlate into an incident.
3. Open the incident. Select a timeline row to see the original log, and use **Include context** to inspect nearby events. **Investigate with AI** shows observed evidence, retrieved document sources, and the actual tool trace. The first model call may take longer while Ollama loads the weights.
4. Use **Log explorer** to filter the original records. Try **Which service generated the most errors?** in the assistant.
5. Try another scenario. A latency scenario queued immediately after startup waits for eight successful requests to establish a baseline. **Reset** opens a new demo session and preserves labelled history. **Stop** ends sample traffic.
6. Open **Evaluation** to inspect the measured HDFS results, retrieval comparison, and processing tests.

For a live system, register a readable local file or directory in **Sources**. Directory monitoring is nonrecursive and accepts `.log`, `.txt`, `.jsonl`, and `.ndjson` files. Initial registration reads existing complete records and continues from the saved offset. Historical import accepts up to 5 MiB per file. Replay supports imports with up to 5,000 records and rates from 1 to 100 events per second. It preserves event timestamps while presenting records in order.

Register independent systems as separate sources. SignalDeck scopes incident grouping and statistical history to each registered source. For timezone-less syslog records it uses the Mac's local timezone. For a syslog collection in another zone, set an IANA timezone at launch, such as `SIGNALDECK_SYSLOG_TZ=America/New_York ./run.sh`. The setting applies to newly read timezone-less syslog records and is shared by sources in that process.

## Host a public demo

The `Dockerfile` builds a hosted copy in public demo mode (`SIGNALDECK_PUBLIC_DEMO=1`). It starts demo traffic on its own and runs one database failure about 20 seconds later, so visitors arrive to a live incident. Visitors can run more failure scenarios, open incidents, search logs, ask the assistant and read the evaluation. Adding log sources, imports and replay are turned off, because they would read files on the server. Each visitor is limited to 40 actions a minute, and data clears whenever the server restarts.

Try it locally with Docker:

```bash
docker build -t signaldeck .
docker run -p 8000:8000 -e SIGNALDECK_ALLOWED_HOSTS=localhost signaldeck
```

Then open http://localhost:8000.

To host it on [Render](https://render.com), create a Blueprint from this repository: `render.yaml` sets up a free web service, and the app accepts Render's host name automatically. On another host, set `SIGNALDECK_ALLOWED_HOSTS` to the site's domain. A hosted copy has no local AI model, so the assistant answers from log evidence without a written analysis.

## Reproduce the checks

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q

npm --prefix frontend run build
npm --prefix frontend run test:e2e
SIGNALDECK_E2E_MODEL=llama3.2:latest npm --prefix frontend run test:e2e

caffeinate -is .venv/bin/python -m scripts.validate_live_detector .local/independent-validation/dev
caffeinate -is .venv/bin/python -m scripts.collect_live_workloads .local/rolling/steady
caffeinate -is .venv/bin/python -m scripts.collect_live_workloads .local/rolling/dense --interval .1
.venv/bin/python -m scripts.evaluate_adaptive_detection

./scripts/fetch_benchmark.sh
OPENBLAS_NUM_THREADS=2 .venv/bin/python scripts/evaluate_ml.py
.venv/bin/python -m scripts.evaluate_rag
.venv/bin/python -m scripts.evaluate_investigation
.venv/bin/python -m scripts.evaluate_live
OPENBLAS_NUM_THREADS=2 .venv/bin/python -m scripts.evaluate_job_models
.venv/bin/python -m scripts.evaluate_system --extended-stream
```

The browser tests use an installed Google Chrome. The retrieval evaluation uses the local Ollama runtime. To add a runbook, put a Markdown file in [knowledge](knowledge) with `Title:` and `Source:` lines, an HTTPS source, and `##` headings. Restart to load the files. Text and metadata are indexed together. Content should come from sources you are authorized to use.

[Architecture](docs/ARCHITECTURE.md) · [Dataset and methodology](docs/DATASET.md) · [Adaptive detection](docs/ADAPTIVE_DETECTION.md) · [Structured telemetry](docs/TELEMETRY.md) · [Observability limits](docs/OBSERVABILITY_LIMITS.md) · [Rolling detector evaluation](docs/ROLLING_DETECTION.md) · [Reliability audit and requirement status](docs/RELIABILITY.md) · [Case study](docs/CASE_STUDY.md) · [Demo recording](docs/DEMO.md) · [Progress tracker](ROADMAP.md)
