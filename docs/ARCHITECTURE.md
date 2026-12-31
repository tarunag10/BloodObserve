# BloodObserve architecture

## Layers

1. **Domain (`workflow.blood`)** — pure, capability-free functions and records.
   - `Item { level: str, latency_ms: u64 }`, `Request { items: Vec<Item> }`.
   - `Response` carries `ok`, `error`, `errors`, `total_ms`, `max_ms`, per-severity counts (`debug_count`, `info_count`, `warn_count`, `error_count`), `event_count`, `min_ms`, `avg_ms`, `error_rate_pct`, `p95_ms`.
   - `plan(Request) -> Response` validates item count, level membership and total-latency overflow before aggregating. Rejections call `bad(message)` which zeroes every numeric field.
   - `nearest_rank(sorted, pct)` implements the nearest-rank percentile (`ceil(pct*n/100)`-th smallest).
   - `process_json(text)` checks the byte cap, decodes `Request` and encodes the planned response.
   - Constants: `MAX_ITEMS = 4096`, `MAX_INPUT_BYTES = 1048576`.
2. **CLI shell (`main.blood`)** — `blood_observe.main` reads at most `MAX_INPUT_BYTES + 1` bytes from stdin, calls `process_json`, writes the response, and maps `IoError` to exit 1 and malformed UTF-8/JSON to exit 2. Domain rejections still exit 0 because they are valid JSON responses.
3. **Desktop kernel (`desktop/kernel.blood`)** — `observe_desktop` mirror of the domain up to (but excluding) the benchmark functions. CI asserts this file equals `workflow.blood` with only the namespace rename.
4. **Desktop app (`desktop/main.blood`)** — `State` holds editable input plus rendered summary lines; `Msg` has `Edit`, `Analyze`, `LoadSample`, `Clear`. `analyze_summary` decodes the domain response and fills `Summary`; `analyze` flattens it to the status string; `on` updates state; `draw` renders header, description, field, buttons and summary panel.
5. **Tests and evals** — `workflow_tests.blood` (13 domain tests), `desktop/desktop_tests.blood` (8 UI/state tests including a scene activation), `evals/eval_tests.blood` (4 scorer tests). `tests/integration.py` runs the built CLI against exact-JSON fixtures and malformed inputs. `evals/run.py` builds `evals/eval_app` from `blood_observe.eval_app.main` and runs it against 15 held-out cases, failing below 9000 bps.

## Data flow

```
stdin JSON -> main.blood (byte cap) -> workflow.process_json
  -> decode Request -> plan validation/aggregation -> encode Response -> stdout
```

Desktop flow: UI field edits -> `Msg.Edit` -> `State.input`; Analyze -> `analyze_summary` -> `process_json` (same domain) -> `Summary` lines -> `apply_summary`; Clear/LoadSample reset lines to placeholders.

## Determinism and safety

- No network, filesystem or environment access in the domain; the CLI and eval harness declare only `.Stdio` (+ `.Fs`, `.Env` for evals; desktop needs `ui` FFI allowance).
- All arithmetic is integer; `total_ms` uses overflow checking and rejects instead of wrapping.
- `error_rate_pct` and `avg_ms` round deterministically (nearest, half up); `p95_ms` uses nearest-rank.

## Bounds

- 4096 events per request; 1 MiB input text; `u64` latency. The 4096-item benchmark builds its dataset once and measures `plan` in a loop; the CLI benchmark measures `process_json` on a small fixture.
