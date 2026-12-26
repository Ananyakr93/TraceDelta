# Stockroom: independent real API acceptance fixture

This is a separate fictional inventory application, not part of the TraceDelta demo engine. It uses a local SQLite database with 200,000 generated inventory rows. All route measurements execute real SQL. No artificial sleep or network fault is injected in this app.

## Run

1. Keep TraceDelta running using START_TRACEDELTA.bat.
2. Double-click START_STOCKROOM_API.bat (bundled Python 3.13, Git installed; no additional packages). Wait until the six local addresses print.
3. In **Real API → Connect application**, click **Import configuration** and choose `examples/stockroom_api/run/tracedelta-config.json`. Review and authorize these read-only test servers; click Run matched comparison. The inventory endpoint should be significantly slower while the health endpoint should remain healthy. Timing is machine-dependent.
4. In Diagnose, use the generated checkout `examples/stockroom_api/run/git-repo` (absolute folder), baseline ref `baseline` and candidate ref `candidate`. Read revision changes. Load `examples/stockroom_api/run/stockroom-otlp.json` in the trace importer.
5. Configure three independent restoration variants using the ports below. Use cost 1, experiment budget 3, time budget 180 s, and confirm authorization. Select /api/inventory.
6. In Verify, use the fixed-version URL from the table; authorize and run. Export JSON and Markdown through Compare and reopen in History.
7. Ctrl+C in the Stockroom console to stop its six child processes.

| Version | Address | Restored change |
|---|---|---|
| Baseline | http://127.0.0.1:19121 | Indexed batch |
| Candidate | http://127.0.0.1:19122 | Case-insensitive SQL expression + per-item queries |
| Restore indexed lookup | http://127.0.0.1:19123 | query.py |
| Restore batching | http://127.0.0.1:19124 | service.py |
| Restore both | http://127.0.0.1:19125 | query.py,service.py |
| Fixed | http://127.0.0.1:19126 | Canonical case normalization + indexed batched lookup |

Each variant executes distinct physical source files in a separate Python process against a read-only synthetic SQLite database. The repository has genuine local baseline, candidate, and fixed commits. Candidate SQL uses lower(sku), which prevents use of the SKU index, and performs separate SELECTs for each SKU. The fixed version normalizes known ASCII SKU input before using the indexed column and returns the same response. Trace IDs are supplied by TraceDelta and emitted into real OTLP-shaped JSON spans. The fixture is not independently developed open source or a production workload; it is a realistic controlled integration test and does not establish superiority over competing tools.

The runtime DB, checkout, generated settings, spans and report history are not included in the source distribution. Recreate them by running the launcher.
