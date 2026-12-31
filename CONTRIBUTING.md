# Contributing to BloodObserve

Thanks for helping improve BloodObserve.

## Setup

- Install Blood `0.0.28` (`anomalyco/blood` release `v0.0.28`) and a C compiler (`clang`).
- Run `blood pkg lock` in the repository root and in `desktop/` to fetch dependencies.

## Local checks

Run these before every commit (CI runs the same set):

```sh
blood pkg lock
blood check
blood lint
blood test
blood test --engine native
blood build blood_observe.main -o app
python3 tests/integration.py
blood bench
python3 evals/run.py
```

Desktop changes also require:

```sh
cd desktop
blood pkg lock
blood check
blood lint
blood test
blood test --engine native
```

## Conventions

- Keep `desktop/kernel.blood` identical to `workflow.blood` up to the benchmark functions; CI verifies this equality and allows only the namespace rename. Edit `workflow.blood` first, then regenerate the kernel.
- Keep the response contract stable: add fields, do not rename or repurpose existing ones. Preserve existing error strings (`item limit`, `unknown level`, `latency overflow`).
- Every domain change needs workflow tests and updated `tests/cases.json` / `evals/cases.json` expectations.
- One statement per line in Blood source, `//` comments only, no trailing semicolons.
- Update `CHANGELOG.md` and the README contract when behavior changes.
