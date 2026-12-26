# Stockroom Real API validation (Windows, 2026-12-26)

## Purpose and scope
Separate, independently running fictional inventory application, not the built-in demo. SQLite has 200,000 generated rows. The baseline uses one indexed batch query; candidate uses lower(sku) and separate queries for twelve SKUs. Six separate Python processes serve the two original versions, three restoration variants and fixed version. No intentional sleep or precomputed latency values. Actual Git commits changed query.py and service.py. SQLite EXPLAIN QUERY PLAN independently confirmed:
- Indexed predicate: SEARCH inventory USING INDEX sqlite_autoindex_inventory_1 (sku=?)
- Candidate expression predicate: SCAN inventory

## Observed performance
| Measured route | Baseline p95 | Candidate p95 | Result |
|---|---:|---:|---|
| /api/inventory | 35.0 ms | 1414.8 ms | Regression |
| /api/health | 29.1 ms | 30.6 ms | Within tolerance |

Six paired blocks, four requests per version per block. Exact response hashes matched, zero invalid responses. Inventory delta interval 1078.9 to 1731.0 ms; 45 ms practical tolerance. 96 correlated request trace IDs and 408 measured spans. Median extra query.select self-time was 1151.1 ms, with a matching changed source file. Actual local Git diff: M query.py and M service.py.

Restoration trials: indexed lookup alone, -1259.1 ms (within baseline tolerance); batching alone, -982.0 ms (residual regression); both, -1252.6 ms (within tolerance). Shared matched factorial contrast +988.4 ms, interval 768.1 to 1209.2 ms, exact response equivalence. This is evidence of a non-additive latency effect under the supplied versions, not universal causal proof. Fix verification remeasured healthy 36.8 ms, regressed 1227.1 ms, fixed 34.9 ms; exact response matched, healthy route preserved. No comparison to third-party products performed.

## Browser acceptance
PASS: real endpoint connection, editable routes, add/remove, configuration save/load and authorization reset; matched comparison and charts; route-level reproduction download and import; local Git metadata; actual OTLP JSON file import and source match; prioritized restoration and factorial; three-version fix verification; JSON and Markdown download and content validation; real history reopening; 390px mobile layout; real job cancellation; zero JavaScript exceptions. Windows intermittent local socket failures retried as designed; no security/OS changes.

A cancellation edge case (new cancelled job replacing the prior report ID) was corrected. A separate native Chrome regression test passed: previous report ID and comparison remained intact after cancel, zero JavaScript exceptions. Existing address guard, exact mismatch and idempotency tests had passed in earlier native suite. The advanced Go lab, real production load, remote and stateful APIs are outside this test. This is a controlled real integration fixture, not an independent third-party benchmark, and does not establish superiority over other tools.

## Reproduce
See examples/stockroom_api/README.md, START_STOCKROOM_API.bat, tests/real_stockroom_browser.cjs, tests/real_cancel_browser.cjs. Exported synthetic fixture evidence is stockroom-real-report.json / stockroom-real-summary.md.
