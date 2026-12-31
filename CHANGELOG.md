# Changelog

## v1.0.0 (2026-12-31)

- Toolchain pinned to Blood `0.0.28` (root + desktop packages, CI workflows and SHA-256).
- Domain completion: per-severity counts (`debug_count`, `info_count`, `warn_count`, `error_count`), `event_count`, latency `min_ms`/`max_ms`/`avg_ms`, `error_rate_pct`, nearest-rank `p95_ms`; existing `ok`, `error`, `errors`, `total_ms`, `max_ms` semantics preserved.
- Levels: `debug`, `info`, `warn`, `error` (debug now accepted; unknown levels still rejected with `unknown level`).
- Validation: item limit 4096 (`item limit`), input text limit 1 MiB (`input too large`), overflow-safe total latency (`latency overflow`).
- `workflow_tests.blood`: 13 tests covering severity counts, unknown levels, empty/single input, overflow, item limits, p95 nearest-rank, error-rate math, determinism, average rounding and warn semantics.
- Added `bench_percentiles` alongside `bench_workflow`; `blood bench` runs both.
- Desktop app expanded: editable input, Analyze / Load sample / Clear buttons, summary panel with severity counts, errors, total, max, avg, p95, error rate and status line; 8 desktop tests.
- Added `evals/` held-out harness (15 cases, scorer unit tests, `eval.blood`, `run.py`) with 9000 bps threshold.
- Integration fixtures expanded to 10 exact-JSON cases plus malformed-input exit code `2` checks.
- Documentation: rewritten `README.md`, `docs/ARCHITECTURE.md`, `desktop/README.md`, `evals/README.md`, `CONTRIBUTING.md`, `LICENSE` (MIT), examples and changelog.

## v0.1.0

- Initial experimental BloodObserve CLI: `Item`/`Request`/`Response`, `plan`, `process_json`, 3 workflow tests, desktop prototype and integration fixtures.
