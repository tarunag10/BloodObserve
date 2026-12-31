# BloodObserve

**Status: complete — v1.0.0.** Native Blood JSON CLI that aggregates bounded telemetry events by severity, counts error events and computes latency statistics (total, maximum, minimum, average, p95).

Part of [BloodWorks](https://github.com/tarunag10/BloodWorks); consumes immutable core 0.1.1 (`packages/core`). Requires Blood 0.0.28 and Clang.

## Capabilities

- Accepts one JSON object on stdin: `{"items":[{"level":"debug|info|warn|error","latency_ms":u64}]}`.
- Per-severity counts: `debug_count`, `info_count`, `warn_count`, `error_count`.
- Existing fields preserved: `ok`, `error`, `errors` (error-level event count), `total_ms` (overflow-safe sum), `max_ms`.
- Additional statistics: `event_count`, `min_ms`, `avg_ms` (round half up, guarded to 0 for empty input), `error_rate_pct` (rounded nearest integer percent), `p95_ms` (nearest-rank over sorted latencies).
- Validation: at most 4096 items (`item limit`), at most 1 MiB of input text (`input too large`), only the four documented levels (`unknown level`), cumulative latency must fit in `u64` (`latency overflow`).
- Exit codes: `0` success, `1` I/O failure, `2` malformed JSON or malformed UTF-8.

## JSON contract

Input:

```json
{"items":[{"level":"debug","latency_ms":10},{"level":"info","latency_ms":20},{"level":"warn","latency_ms":30},{"level":"error","latency_ms":40}]}
```

Output (stdout, single JSON object):

```json
{"ok":true,"error":"","errors":1,"total_ms":100,"max_ms":40,"debug_count":1,"info_count":1,"warn_count":1,"error_count":1,"event_count":4,"min_ms":10,"avg_ms":25,"error_rate_pct":25,"p95_ms":40}
```

Domain rejections return `ok:false` with an `error` string and all numeric fields zero. Request-level errors do not exit non-zero; only malformed JSON/UTF-8 exits `2`.

## Limits and semantics

| Constraint | Value |
| --- | --- |
| Items per request | `4096` (`MAX_ITEMS`) |
| Input text | `1048576` bytes (`MAX_INPUT_BYTES`, 1 MiB) |
| Levels | `"debug"`, `"info"`, `"warn"`, `"error"` |
| Latency | unsigned 64-bit milliseconds per event; cumulative `total_ms` must not overflow `u64` (`latency overflow`) |
| `avg_ms` | integer division with round-half-up; `0` when `event_count == 0` |
| `error_rate_pct` | `errors * 100 / event_count`, rounded nearest; `0` when empty |
| `p95_ms` | nearest-rank: `ceil(95 * n / 100)`-th smallest latency; `0` when empty |
| `min_ms` | smallest latency, or `0` when empty |

## Commands

```sh
blood pkg lock
blood pkg fetch
blood check
blood lint
blood test
blood test --engine native
blood build blood_observe.main -o app
python3 tests/integration.py
blood bench
python3 evals/run.py
```

`examples/valid.json` is accepted; `examples/invalid.json` returns `ok:false` with `unknown level`.

## Desktop app

`desktop/` contains a native Blood UI (`observe_desktop`) over the same domain kernel (`desktop/kernel.blood` mirrors `workflow.blood` below the benchmark functions). The window shows a header and description, an editable JSON field, **Analyze**, **Load sample** and **Clear** buttons, and a summary panel with counts by severity, errors, total, max, avg, p95, error rate and a status line. Run with:

```sh
cd desktop
blood pkg lock
blood check
blood test
blood build observe_desktop.main -o observe-desktop
```

## Architecture

- `workflow.blood` — pure domain types (`Item`, `Request`, `Response`), `plan`, `process_json`, `nearest_rank`, `MAX_ITEMS`, `MAX_INPUT_BYTES`, and benchmarks.
- `main.blood` — stdin/stdout shell; reads at most `MAX_INPUT_BYTES + 1` bytes and maps failures to exit codes.
- `desktop/` — kernel mirror, UI state machine (`Msg`, `State`, `Summary`, `draw`, `on`), desktop tests.
- `evals/` — held-out evaluation harness (`eval.blood`, `eval_tests.blood`, `run.py`, `cases.json`) scoring `process_json` against golden responses, exit 0 only at >= 9000 bps.
- `tests/` — integration fixtures and Python runner asserting exact JSON equality plus malformed-input exit code `2`.
- `docs/ARCHITECTURE.md` — deeper layer and data-flow notes.

## Limitations

- Telemetry arrives only as one bounded JSON document on stdin; there is no streaming, file watching, network ingestion or persistence.
- The 1 MiB/4096-item caps bound memory and latency but are not tuned for high-throughput workloads; overflow is rejected rather than saturated.
- Percentiles are computed by sorting all latencies per request; only `p95_ms` is exposed (no configurable percentile or histogram).
- `avg_ms` and `error_rate_pct` are rounded integers, not floating point, to keep the contract deterministic across platforms.
- `blood bench` measures small/4096-item in-memory fixtures, not end-to-end process I/O.
- The desktop app is a single-window local tool with no settings persistence or file picker; it analyzes text typed/pasted into the field.
- CI checks run on Linux x86_64 with the pinned Blood 0.0.28 toolchain only.
