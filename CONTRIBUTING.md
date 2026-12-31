# Contributing to BloodObserve

## Setup

- Install Blood `0.0.28` (`anomalyco/blood` release `v0.0.28`) and clang.
- `export PATH="$HOME/.blood/bin:$PATH" && export BLOOD_CC=$HOME/.local/clang18/bin/clang`
- `blood pkg fetch`

## Local checks (CI runs the same set)

```sh
blood check
blood lint            # advisory; exits 0 with lint notes
blood test            # 32 tests, native
blood test --engine vm   # pure engine tests; the 1M round-trip exceeds the VM step budget
blood build -o app
python3 bench/bench.py --runs 1 --reps 2 --n 5000   # benchmark smoke
```

## Conventions

- `engine/` stays pure (no effects): I/O lives in `main.blood` (`load_store`/`write_segment`) and
  `server.blood`; the engine works on bytes and values so it is VM-testable.
- Block and segment layouts are mirrored byte-for-byte by `bench/baseline.py`; change both together
  and keep `encode_bytes` equal in the bench (bench.py prints a note if they diverge).
- `blood` syntax: one statement per line, `let` locals (no `let mut`), `mut` only on parameters and
  call-site arguments, `//` comments only.
- Add engine tests next to the code (`engine/*.blood`) or as differential tests in
  `engine_tests.blood`; HTTP tests go in `server_tests.blood` using `provide { App("") }` + `http.call`.
- Update `README.md` numbers only from a command you ran; update `CHANGELOG.md` for behaviour changes.
