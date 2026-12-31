# Evals

Held-out evaluation harness for BloodObserve.

## Methodology

- **Golden cases**: `evals/cases.json` contains 15 held-out cases, each with an `id`, a raw JSON `input` string (fed to `process_json`) and an `expected` `Response` object. Cases cover each severity, empty input, single events, zero and maximum (`u64::MAX`) latencies, unsorted/duplicate values, p95 nearest-rank boundaries, average and error-rate rounding, unknown levels, overflow rejection and a 100-event mixed request.
- **Scorer**: `evals/eval.blood` decodes `process_json` output and compares every `Response` field with `responses_equal`. A decode failure counts as a failed case.
- **Metric**: `pass_rate_bps = round(10000 * passed / total)` basis points, computed with integer half-up rounding (`score_bps`). The threshold is `9000` bps (90%).
- **Exit contract**: `eval_main` writes `{total, passed, failed, pass_rate_bps, failed_ids}` as JSON to stdout and exits `0` iff `pass_rate_bps >= 9000`.

## Running

```sh
python3 evals/run.py
python3 evals/run.py path/to/other-cases.json
```

`run.py` builds `blood_observe.eval_app.main` to `evals/eval_app`, executes it with the cases path, parses the JSON report, prints a one-line summary and exits non-zero if the binary failed or the threshold was not met. Scorer helpers are unit-tested in `evals/eval_tests.blood` and run by `blood test`.
