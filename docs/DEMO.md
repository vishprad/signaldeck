# Recording an interview demo

Use the built-in macOS recorder with Shift–Command–5. Capture the SignalDeck window with the Overview in view. Use a fresh data directory if you want an empty incident feed.

| Time | Show |
| --- | --- |
| 0:00–0:15 | Start the demo. Point out normal traffic reaching the dashboard from a local log file. |
| 0:15–0:35 | Run the database scenario and open the incident. Show related signals from the database, orders service, and gateway. |
| 0:35–0:55 | Open the earliest database event. Explain how the request ID and time window grouped the logs. |
| 0:55–1:20 | Ask what happened and what to check first. Show the retrieved runbook, exact log evidence, and execution trace. |
| 1:20–1:40 | Ask for the service with the most errors. Open Evaluation and explain the benchmark split and the difference between HDFS trace scoring and live detection. |

Warm up Ollama before recording by running one incident investigation. For a recurrence example, reset the demo, trigger the database scenario again, and search for the earlier incident from its successor.
