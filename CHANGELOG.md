# Changelog

## v0.2.0 (2026-12-31)

Rebuilt as a real columnar observability store in Blood 0.0.28.

- **Engine** (`engine/`): 1024-event columnar blocks — Gorilla-style delta-of-delta ZigZag
  timestamps, u8 levels, ZigZag latency/status columns, service/attrs/message dictionaries,
  per-block term postings; `seg-<id>.bos` segments with footer block table + term → block index;
  store with `add`/`seal`/`load_segment`/`prune_oldest`; query engine with footer/term-index
  pruning, row filters, exact count/avg/p50/p95/p99, `group_by` (service|level|minute),
  `histogram(bucket_ms)` and top-k services; deterministic synthetic generator.
- **CLI**: `ingest`, `query`, `agg`, `bench`, `gen`, `serve`, `help`.
- **HTTP API + dashboard**: `/`, `/api/health`, `/api/stats`, `/api/ingest`, `/api/query`,
  `/api/agg`, `/api/histogram`; seeds 5000 events on first start; dark UI with stat cards, canvas
  histogram + p95 overlay, per-service table, filterable live logs, auto-refresh, demo button.
- **Tests**: 32 tests green native (`blood test`), including differential engine tests (term-index
  pruning vs brute force, aggregations vs naive reference), persistence round trip, 1M-event round
  trip and 8 HTTP tests.
- **Benchmark**: `bench/bench.py` vs pure-Python same-algorithm baseline and sqlite3 on 200k
  events; results in `bench/results.json`; README has the measured tables and stated losses.
- **Docs**: rewritten `README.md`, `docs/ARCHITECTURE.md`, `CONTRIBUTING.md`.
- Removed the pre-0.2.0 JSON-cli/desktop/evals layout (`workflow.blood`, `desktop/`, `evals/`,
  `tests/`, `scripts/`, `examples/`, `bloodworks` dependency).

## v1.0.0 (previous)

- Native Blood JSON CLI aggregating bounded telemetry items by severity; superseded by v0.2.0.
