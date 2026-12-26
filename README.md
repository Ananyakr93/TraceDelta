<div align="center">

# TraceDelta

**Find the change that made your API slower.**

Local-first performance regression investigation for backend developers.

[![CI](https://github.com/Ananyakr93/TraceDelta/actions/workflows/ci.yml/badge.svg)](https://github.com/Ananyakr93/TraceDelta/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Ananyakr93/TraceDelta?label=release)](https://github.com/Ananyakr93/TraceDelta/releases/latest)
[![License](https://img.shields.io/badge/license-Apache%202.0-176b5d)](LICENSE)

[Try live interactive demo](https://ananyakr93.github.io/TraceDelta/) · [Download for Windows](https://github.com/Ananyakr93/TraceDelta/releases/latest) · [How it works](#how-it-works) · [Measured validation](#measured-validation) · [Build from source](#build-from-source)

</div>

## Why TraceDelta?

Existing load tests tell you *that* a release became slower. Profilers and traces help narrow the suspects. TraceDelta brings those steps into one investigation: compare two running versions, distinguish meaningful slowdown from measurement noise, connect evidence to changed files, measure controlled restorations, and verify a proposed fix against the original baseline.

It is built for **authorized local API testing**, without uploading source code or test responses. It complements existing profilers and CI rather than claiming to replace them.

<p align="center">
<img src="evidence/stockroom-real-compare.png" alt="TraceDelta comparison from an actual Stockroom API test: baseline 35 ms, candidate 1414.8 ms, exact response matched" width="100%">
</p>

## Features

| Stage | What it does |
| :--- | :--- |
| Connect | Configure two local HTTP versions, endpoints, expected status, exact-response checks and measurement budget. |
| Compare | Alternate matched requests, compare block P95 latency, estimate bootstrap intervals and practical thresholds; flag inconclusive evidence. |
| Diagnose | Read local Git diffs, correlate OTLP spans by W3C trace IDs, prioritize developer-supplied restoration variants. |
| Interaction analysis | Measure single and joint reversals in shared blocks to distinguish compounded effects from isolated changes. |
| Verify | Re-measure healthy, regressed and fixed versions; check whether latency and response correctness were restored. |
| Evidence | Reopen local history, export JSON/Markdown reports and a route-level reproduction configuration. |

**Demo Lab:** automatically starts local API fixtures for a query/cache interaction, slow query or healthy release. Runs the same engine and pages as Real API mode. **Advanced Go Lab:** a separate distributed checkout fixture with network, database, retry, pool and CPU fault experiments, dependency graphs, traces, resource telemetry and optional ML-ranking research.

## Try the public demo

[Open the interactive workspace](https://ananyakr93.github.io/TraceDelta/) and explore two recorded, controlled investigations. Select a case, compare actual matched latency bars, filter trace evidence, reveal measured restoration trials and the interaction effect, review fix verification, and export a compact evidence record. The public site is a static replay of recorded measurements, not a live API tester. Use the portable application below to run new experiments privately.

## Quick start (Windows x64)

1. Download the portable ZIP from [GitHub Releases](https://github.com/Ananyakr93/TraceDelta/releases/latest).
2. Extract the whole archive.
3. Double-click **START_TRACEDELTA.bat**. Keep its terminal open and choose **Demo Lab**.

The release bundles the required Python runtime, libraries and Go fixture; no Go, pip, Docker, Node.js or system-wide installation is needed for the main dashboard. Open the localhost address printed in the terminal if the browser does not open automatically. Stop the server with Ctrl+C. The Go binary is unsigned; do not disable OS protections to run it.

### Test your own API

Run an old and a new authorized version on different local ports. Choose Real API mode, configure a safe repeatable GET endpoint and run a matched comparison. If you use Git and OpenTelemetry, supply local revision refs and the trace export. To diagnose changes, start isolated additional versions with selected changes reversed. To verify, supply a fixed version.

For an independently running example included in the release, start **START_STOCKROOM_API.bat** (Git must be available). Import its generated configuration and follow the [Stockroom walkthrough](examples/stockroom_api/README.md). See the [workbench guide](docs/REAL_APP_WORKBENCH.md) for detailed usage and statistical assumptions.

## How it works

~~~mermaid
flowchart LR
    A["Baseline API"] --> C["Matched HTTP measurements"]
    B["Candidate API"] --> C
    C --> D["P95, bootstrap intervals & response hashes"]
    D --> E["Regression evidence"]
    G["Local Git changes"] --> F["Prioritized restoration trials"]
    T["Correlated OTLP spans"] --> F
    E --> F
    F --> I["Shared-block interaction test"]
    I --> V["Three-version fix verification"]
    V --> H["Local JSON history & reports"]
~~~

- **Measurement:** alternating blocks, bounded timeouts, deterministic bootstrap resampling, an explicit minimum meaningful slowdown and independent confirmation of inconclusive comparisons.
- **Evidence correlation:** injected trace IDs match observed spans; operation self-time is an approximation, not definitive root-cause proof.
- **Controlled experiments:** rank restoration variants using trace evidence and estimated costs, then measure real HTTP traffic within a selected experiment budget.
- **Interaction effect:** calculate the paired contrast AB − A − B + neither, with uncertainty and exact-response checks. A supported non-additive effect identifies the interplay among supplied versions.
- **Fix:** require original regression reproduction, meaningful improvement and baseline tolerance; verify unaffected endpoints as controls.

## Measured validation

A separate fictional inventory API, **Stockroom**, runs against 200,000 SQLite records. Its new release changed both the indexed query and batching strategy. These are actual source revisions, SQL executions and HTTP measurements, not precomputed demo timings.

| Endpoint | Baseline block P95 | Candidate block P95 | Verdict |
| :--- | ---: | ---: | :--- |
| /api/inventory | 35.0 ms | 1,414.8 ms | Regression |
| /api/health | 29.1 ms | 30.6 ms | Within tolerance |

- **40.5×** slower inventory response in the controlled initial comparison; identical response hashes, no invalid responses.
- Git identified two changed files; 96 request trace IDs matched **408 spans**.
- Query reversal alone restored baseline tolerance; batching reversal improved performance but left a residual regression.
- Matched interaction contrast **+988.4 ms**, interval 768.1–1,209.2 ms.
- Fresh three-version verification: healthy 36.8 ms, regressed 1,227.1 ms, fixed **34.9 ms**, with the health route preserved.

Native Chrome verification covered the full workflow, configuration import/export, local Git, OTLP import, restoration, fix, report downloads, history, mobile layout and cancellation. No JavaScript exceptions were recorded in the successful runs.

[Validation notes and SQL query plans](evidence/stockroom-real-validation.md) · [Raw measured JSON evidence](evidence/stockroom-real-report.json)

These are controlled local test results on Windows, not general performance claims or an independent third-party benchmark.

## Technical stack

| Layer | Implementation |
| :--- | :--- |
| Workbench | Python, FastAPI, Uvicorn, vanilla JavaScript |
| Advanced UI & fixture | React, TypeScript, Go multi-service HTTP |
| Data & telemetry | SQLite, optional PostgreSQL, OpenTelemetry / OTLP |
| Diagnosis | Pairwise statistics, trace correlation, budgeted experiments, shared-block factorial contrast |
| Engineering | Git, automated Python/Go tests, GitHub Actions, portable runtime |

## Build from source

For developers who want to modify TraceDelta, install Python 3.13 and Go 1.23+. The prebuilt advanced UI is checked in for convenience; Node.js 22 is only necessary to rebuild it.

~~~bash
git clone https://github.com/Ananyakr93/TraceDelta.git
cd TraceDelta
python -m venv .venv
# Activate .venv using your platform's activation command.
python -m pip install -e '.[dev,postgres,otel]'
mkdir -p bin
(cd fixture && go build -trimpath -o ../bin/fixture .)
tracedelta serve --binary bin/fixture
~~~

On Windows PowerShell run the setup script:

~~~powershell
powershell -ExecutionPolicy RemoteSigned -File scripts/setup.ps1
.\.venv\Scripts\python.exe -m tracedelta.cli serve --binary bin/fixture.exe
~~~

Visit http://127.0.0.1:8765. **Do not expose the service on a public network.** If you rebuild the advanced UI, run npm ci and npm run build from frontend; this preserves the separate workbench.

Run Python tests with the environment activated:

~~~bash
TD_FIXTURE=bin/fixture python -m pytest -q
(cd fixture && go test ./... && go vet ./...)
~~~

On Windows use the environment variable TD_FIXTURE pointing to bin/fixture.exe. The source branch intentionally omits large optional training datasets and generated artifacts; tests requiring those datasets skip when absent. Native Windows Chrome acceptance scripts in tests/ can run using the portable release and a locally installed Node.js/Chrome/Git; close any other Stockroom instance first.

## Scope and limitations

- Read-only loopback HTTP GET endpoints; no authentication credentials, remote hosts, redirects or arbitrary source execution.
- Developers provide running versions/restoration variants. TraceDelta does not automatically rewrite, revert or deploy their code.
- Response hashing checks equality, not complete semantic correctness. Same-host timing remains sensitive to resource variation. Small sample intervals can be inconclusive.
- No production-grade multi-user authentication, remote load generator or generalized causal attribution. Real mode does not currently measure per-process CPU/memory.
- A controlled test demonstrates feasibility; a comparison against independent real applications and existing debugging tools is future work.

## License

[Apache-2.0](LICENSE). The downloadable runtime contains third-party licenses and build provenance. Keep report and trace data private unless you have verified that they are safe to share. See [Security](SECURITY.md).
