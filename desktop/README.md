# BloodObserve native desktop app

A small native Blood UI over the BloodObserve domain kernel. It aggregates bounded telemetry events by severity and summarizes latency; it makes no network requests.

## Features

- Header and description, editable telemetry JSON field prefilled with a sample of five events.
- **Analyze** runs the same `process_json`/`plan` domain as the CLI (via `desktop/kernel.blood`, a mirror of `workflow.blood`).
- **Load sample** restores the sample fixture and resets summary lines.
- **Clear** empties the input and resets summary lines.
- Summary panel: counts by severity (debug/info/warn/error), errors, total latency, max latency, average latency, p95 latency, error rate and a status line (`Ready`, `Analysis complete: N events`, `Invalid JSON`, `Input exceeds 1 MiB`, or the domain error such as `unknown level` / `item limit`).

## Commands

```sh
blood pkg lock
blood pkg fetch
blood check
blood lint
blood test
blood test --engine native
blood build observe_desktop.main -o observe-desktop
```

`desktop_tests.blood` covers initial state, Edit, Analyze happy path, malformed input, validation/cap errors (`unknown level`, 4097-item `item limit`), Clear, Load sample and a UI scene activation of the Analyze button.

## Notes

- `desktop/kernel.blood` must remain identical to `workflow.blood` up to the benchmark functions (namespace renamed); CI verifies this.
- The app keeps all state in memory for the lifetime of the window; there is no settings persistence or file picker.
