# TraceDelta 2.0 — developer workbench

**Purpose:** investigate API performance regressions before release, without depending on GitHub or uploading code.

## Start
1. Double-click START_TRACEDELTA.bat. Choose **Demo lab** from the sidebar to practice, or **Real API** to connect your own two running local versions.
2. Demo starts six isolated local API variants automatically. Select Query + cache interaction, Slow database query or Healthy release. Fictional data, actual HTTP and measured spans. No second launcher is necessary.
3. Run the matched comparison. Inspect per-endpoint P95, blocks, interval and response equality on Compare.
4. In Diagnose, real demo traces are already correlated. Declared scenario changes replace Git metadata; the same engine measures single and joint restoration experiments with the selected budget.
5. In Verify, remeasure baseline, regressed and fixed versions. Save JSON and Markdown evidence; History keeps demo reports separate from real API reports. After restart, old evidence remains readable, but a fresh scenario/comparison is required to run new experiments.
6. The Advanced Go lab retains the original nine-page distributed service experiment. The external START_API_EXAMPLE.bat and Fill external example remain optional for manual connection practice.
Stop the dashboard with Ctrl+C.

## Use with your own API
Run two known versions on distinct *loopback* ports (e.g. two separate local worktrees, containers, or environments). TraceDelta never checks out, executes, or modifies somebody's code. Select local GET routes with stable input (e.g. /items/42). It does not follow redirects, contact remote websites, run mutations, accept credentials in URLs, or capture response bodies. Test in staging only, not against forwarded production endpoints. Exact body mode checks stable matching SHA-256 digests; status-only is weaker and must be supplemented by your existing functional tests.

For deeper diagnosis:
- Optionally enter a local Git repository path and two refs to see changed files, with no remote operations and no changes to the checkout.
- Instrument both versions with OpenTelemetry. TraceDelta sends a W3C traceparent per request. Export OTLP JSON locally (standard resourceSpans / scopeSpans / spans, with hex IDs) and import it. The collector matches only request trace IDs from measured blocks, keeps operation/service names and source basenames, discards all other attributes and records trace coverage. Do not put sensitive information in operation names or filenames. Other exporters/formats need conversion to OTLP JSON.
- Prepare additional local test variants yourself, reverting specific changes in disposable test environments. Choose a measured route and describe each reverted change using a short change name, service/operation name, or source basename. The planner prioritizes trace matches relative to user-estimated cost. It measures original and restored versions, not simulated performance. Without trace data, it uses cost-first ordering. Labels are user declarations, not verified source provenance.
- Supply two single restorations and a combined restoration to enable a shared matched factorial contrast (AB - A - B + neither). A non-zero supported contrast suggests a non-additive latency effect; it is conditional on the versions actually differing as declared. This is not proof of arbitrary application causality.
- Run the fixed version on its own local port. TraceDelta remeasures all three versions in common blocks. It verifies restoration only where performance and response checks support it.
- Export the report or a single observed regressed route configuration, then import the settings on another authorized local staging setup. This is route-level reproduction, not a general sequence minimizer.

## Technical design
FastAPI serves the local UI; Python standard library HTTP client with bounded timeouts, no proxy/redirects, 1 MiB response limit; read-only requests, limited sample and time budgets, warm-up excluded, alternating matched blocks, paired-block bootstrap, multiple comparisons correction, independent confirmation of initial inconclusive comparisons reported separately, not silently pooled. High baseline variation is flagged, not magically corrected. Endpoint latency includes connection, response transfer and client overhead. User-selected exact-response hashes protect against mistaking incorrect output for a performance improvement. The report is stored locally as JSON.

The original Graph/SQLite/Go/ML investigation remains separate and fully available. Real application mode does not claim universal critical-path reconstruction, ML generalization, automated code execution/reversion, remote endpoint testing, authenticated APIs, stateful workflows, high-concurrency load testing, or production deployment orchestration. True runtime resource measurement is limited to the original lab; use your existing profiler for real-app memory and CPU analysis.

The shared factorial experiment is a useful design contribution, not a world-first claim. To establish superiority, benchmark on independent real applications against Git bisect, fixed-order and exhaustive testing (accuracy, time, number of tested variants, false positives). The sample and acceptance tests are controlled demonstrations and do not prove general superiority.

## Test
The tests/demo_browser.cjs native browser test exercises the unified demo workflow; tests/test_demo_lab.py measures the other built-in scenarios. tests/test_workspace.py runs real loopback HTTP endpoints, validates response equality, address guard, control/combined restoration, fix and API persistence. tests/real_stockroom_browser.cjs exercises the native Chrome workflow with Stockroom and includes mobile viewport validation. Test harness requires Node only for browser automation; normal app operation needs no extra installs.
