#!/usr/bin/env python3
"""Measures BloodObserve against a same-algorithm pure-Python baseline and sqlite3.

Corpus: bench/corpus.jsonl, generated once with `./app gen 200000` (fixed seed) and read by all
three engines. Blood runs `./app bench 200000 --file bench/corpus.jsonl --reps 7`; the Python
baseline (bench/baseline.py) implements the same columnar block format, the same segment footer
term index and the same 5 queries; bench/sqlite_baseline.py loads the same rows into an in-memory
sqlite3 table with an index on (ts_ms, service) and runs equivalent SQL.

Each engine is run 3 times; the median of each metric is reported. Result counts (and the p95
latency value, and the group count) are asserted equal across engines before anything is written.

Usage (from repo root, after `blood build -o app`):
    ~/.hermes/cache/scratch/bench-venv/bin/python bench/bench.py [--runs 3] [--reps 7] [--n 200000]
Writes bench/results.json and prints a markdown table.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.path.join(ROOT, "bench")
PY = sys.executable


def host_info() -> dict:
    cpu = "unknown"
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    mem_gb = None
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_gb = round(int(line.split()[1]) / 1024 / 1024, 1)
                    break
    except OSError:
        pass
    try:
        blood_version = subprocess.run(["blood", "--version"], capture_output=True, text=True).stdout.strip()
    except OSError:
        blood_version = "unknown"
    import sqlite3
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu": cpu,
        "cores": os.cpu_count(),
        "mem_gb": mem_gb,
        "python": platform.python_version(),
        "sqlite3": sqlite3.sqlite_version,
        "blood": blood_version,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def run_json(cmd: list[str]) -> dict:
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"command failed ({p.returncode}): {' '.join(cmd)}\n{p.stderr}\n{p.stdout}")
    line = p.stdout.strip().splitlines()[-1]
    try:
        return json.loads(line)
    except json.JSONDecodeError as e:
        raise SystemExit(f"bad JSON from {' '.join(cmd)}: {e}\n{line}")


def ensure_corpus(app: str, n: int) -> str:
    path = os.path.join(BENCH, "corpus.jsonl")
    have = 0
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            have = sum(1 for _ in f)
    if have != n:
        print(f"generating {n} synthetic events -> bench/corpus.jsonl ...", flush=True)
        with open(path, "w", encoding="utf-8") as f:
            p = subprocess.run([app, "gen", str(n)], cwd=ROOT, stdout=f, stderr=subprocess.PIPE, text=True)
            if p.returncode != 0:
                raise SystemExit(f"gen failed: {p.stderr}")
    return path


def signature(res: dict) -> list[tuple]:
    return [(q["name"], q["count"], q["value"]) for q in res["queries"]]


def median(vals: list[float]) -> float:
    return statistics.median(vals)


def median_scalar(runs: list[dict], key: str) -> float:
    return median([r[key] for r in runs])


def median_query(runs: list[dict], name: str, key: str) -> float:
    vals = []
    for r in runs:
        for q in r["queries"]:
            if q["name"] == name:
                vals.append(q[key])
    return median(vals)


QUERY_NAMES = ["time_range_count", "text_timeout", "service_api", "p95_latency", "group_by_service"]
QUERY_LABELS = {
    "time_range_count": "Q1 time-range count (first 40% of span)",
    "text_timeout": "Q2 text term \"timeout\" count",
    "service_api": "Q3 service = \"api\" count",
    "p95_latency": "Q4 exact p95 latency (all events)",
    "group_by_service": "Q5 group_by service (count/p50/p95/p99)",
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--reps", type=int, default=7)
    ap.add_argument("--n", type=int, default=200_000)
    ap.add_argument("--app", default=os.path.join(ROOT, "app"))
    args = ap.parse_args()
    n, reps, runs_n = args.n, args.reps, args.runs

    corpus = ensure_corpus(args.app, n)
    blood_cmd = [args.app, "bench", str(n), "--file", corpus, "--reps", str(reps)]
    py_cmd = [PY, os.path.join(BENCH, "baseline.py"), corpus, "--reps", str(reps)]
    sql_cmd = [PY, os.path.join(BENCH, "sqlite_baseline.py"), corpus, "--reps", str(reps)]

    raw = {"blood": [], "python": [], "sqlite3": []}
    for i in range(runs_n):
        b = run_json(blood_cmd)
        p = run_json(py_cmd)
        s = run_json(sql_cmd)
        for label, res in (("blood", b), ("python", p), ("sqlite3", s)):
            assert res["n"] == n, (label, res["n"], n)
        sb, sp, ss = signature(b), signature(p), signature(s)
        if not (sb == sp == ss):
            raise SystemExit(f"result mismatch run {i}:\nblood  {sb}\npython {sp}\nsqlite {ss}")
        if b["encode_bytes"] != p["encode_bytes"] or b["raw_bytes"] != p["raw_bytes"]:
            print(f"note: encoded bytes differ blood={b['encode_bytes']} python={p['encode_bytes']} "
                  f"raw blood={b['raw_bytes']} python={p['raw_bytes']}", flush=True)
        raw["blood"].append(b)
        raw["python"].append(p)
        raw["sqlite3"].append(s)
        print(f"run {i + 1}/{runs_n} done", flush=True)

    med = {
        "blood": {
            "parse_ns": median_scalar(raw["blood"], "parse_ns"),
            "ingest_ns": median_scalar(raw["blood"], "ingest_ns"),
            "load_ns": median([r["parse_ns"] + r["ingest_ns"] for r in raw["blood"]]),
            "events_per_s": median_scalar(raw["blood"], "events_per_s"),
            "encode_bytes": raw["blood"][0]["encode_bytes"],
            "raw_bytes": raw["blood"][0]["raw_bytes"],
            "bytes_per_event": median_scalar(raw["blood"], "bytes_per_event"),
            "compression_ratio": median_scalar(raw["blood"], "compression_ratio"),
            "decode_ns": median_scalar(raw["blood"], "decode_ns"),
            "agg_ns": median_scalar(raw["blood"], "agg_ns"),
        },
        "python": {
            "parse_ns": median_scalar(raw["python"], "parse_ns"),
            "ingest_ns": median_scalar(raw["python"], "ingest_ns"),
            "load_ns": median([r["parse_ns"] + r["ingest_ns"] for r in raw["python"]]),
            "events_per_s": median_scalar(raw["python"], "events_per_s"),
            "encode_bytes": raw["python"][0]["encode_bytes"],
            "raw_bytes": raw["python"][0]["raw_bytes"],
            "bytes_per_event": median_scalar(raw["python"], "bytes_per_event"),
            "compression_ratio": median_scalar(raw["python"], "compression_ratio"),
            "decode_ns": median_scalar(raw["python"], "decode_ns"),
            "agg_ns": median_scalar(raw["python"], "agg_ns"),
        },
        "sqlite3": {
            "parse_ns": median_scalar(raw["sqlite3"], "parse_ns"),
            "ingest_ns": median_scalar(raw["sqlite3"], "ingest_ns"),
            "load_ns": median([r["parse_ns"] + r["ingest_ns"] for r in raw["sqlite3"]]),
            "events_per_s": median_scalar(raw["sqlite3"], "events_per_s"),
            "agg_ns": median_scalar(raw["sqlite3"], "agg_ns"),
        },
    }
    qmed = {}
    for name in QUERY_NAMES:
        qmed[name] = {
            "blood_count": raw["blood"][0]["queries"][QUERY_NAMES.index(name)]["count"],
            "value": raw["blood"][0]["queries"][QUERY_NAMES.index(name)]["value"],
            "blood_p50_ns": median_query(raw["blood"], name, "p50_ns"),
            "blood_p95_ns": median_query(raw["blood"], name, "p95_ns"),
            "python_p50_ns": median_query(raw["python"], name, "p50_ns"),
            "python_p95_ns": median_query(raw["python"], name, "p95_ns"),
            "sqlite3_p50_ns": median_query(raw["sqlite3"], name, "p50_ns"),
            "sqlite3_p95_ns": median_query(raw["sqlite3"], name, "p95_ns"),
        }

    # honesty: where is Blood slower than the pure-Python baseline / sqlite3?
    losses = []
    for name in QUERY_NAMES:
        q = qmed[name]
        if q["blood_p50_ns"] > q["python_p50_ns"]:
            losses.append(f"{name}: Blood p50 {q['blood_p50_ns'] / 1e6:.3f} ms slower than Python {q['python_p50_ns'] / 1e6:.3f} ms")
        if q["blood_p50_ns"] > q["sqlite3_p50_ns"]:
            losses.append(f"{name}: Blood p50 {q['blood_p50_ns'] / 1e6:.3f} ms slower than sqlite3 {q['sqlite3_p50_ns'] / 1e6:.3f} ms")
    if med["blood"]["ingest_ns"] > med["python"]["ingest_ns"]:
        losses.append("encode: Blood slower than Python baseline")
    if med["blood"]["ingest_ns"] > med["sqlite3"]["ingest_ns"]:
        losses.append("load+encode: Blood slower than sqlite3 insert+index")

    out = {
        "host": host_info(),
        "methodology": {
            "corpus": f"bench/corpus.jsonl: {n} synthetic events from `bloodobserve gen {n}` (fixed seed)",
            "runs": runs_n,
            "reps_per_query": reps,
            "blood": f"./app bench {n} --file bench/corpus.jsonl --reps {reps} (parse + encode + decode + 5 queries)",
            "python": f"{os.path.basename(PY)} bench/baseline.py bench/corpus.jsonl --reps {reps} (same block format, same queries)",
            "sqlite3": f"{os.path.basename(PY)} bench/sqlite_baseline.py bench/corpus.jsonl --reps {reps} (in-memory table, index on (ts_ms, service), SQL queries)",
            "aggregation": "median over runs of the per-run p50 across reps",
            "percentiles": "nearest-rank exact over sorted latencies: index = ceil(p/100*n)-1",
            "cross_check": "result counts (and p95 value, group count) asserted equal across Blood, Python and sqlite3 on every run",
        },
        "n": n,
        "medians": med,
        "queries": qmed,
        "losses": losses,
        "raw_runs": raw,
    }
    with open(os.path.join(BENCH, "results.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)

    ms = lambda ns: f"{ns / 1e6:.3f}"
    print()
    print(f"### Ingest + encode ({n} events, medians of {runs_n} runs)")
    print("| engine | parse ms | encode/load ms | total ms | events/s | bytes/event | compression |")
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for label, key in (("Blood (native)", "blood"), ("Python columnar", "python"), ("sqlite3", "sqlite3")):
        m = med[key]
        bpe = f"{m['bytes_per_event']:.2f}" if "bytes_per_event" in m else "n/a"
        cr = f"{m['compression_ratio']:.2f}×" if "compression_ratio" in m else "n/a"
        print(f"| {label} | {ms(m['parse_ns'])} | {ms(m['ingest_ns'])} | {ms(m['load_ns'])} | {m['events_per_s']:,.0f} | {bpe} | {cr} |")
    print()
    print(f"### Query latency, p50 / p95 in ms (medians of {runs_n} runs, {reps} reps each)")
    print("| query | count | Blood p50 | Blood p95 | Python p50 | Python p95 | sqlite3 p50 | sqlite3 p95 |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for name in QUERY_NAMES:
        q = qmed[name]
        print(f"| {QUERY_LABELS[name]} | {q['blood_count']:,} | {ms(q['blood_p50_ns'])} | {ms(q['blood_p95_ns'])} | "
              f"{ms(q['python_p50_ns'])} | {ms(q['python_p95_ns'])} | {ms(q['sqlite3_p50_ns'])} | {ms(q['sqlite3_p95_ns'])} |")
    print()
    print("| aggregate | Blood p50 ms | Python p50 ms | sqlite3 p50 ms |")
    print("| --- | --- | --- | --- |")
    print(f"| group_by service (whole store) | {ms(med['blood']['agg_ns'])} | {ms(med['python']['agg_ns'])} | {ms(med['sqlite3']['agg_ns'])} |")
    print(f"| decode all blocks (round trip) | {ms(med['blood']['decode_ns'])} | {ms(med['python']['decode_ns'])} | n/a |")
    print()
    if losses:
        print("Losses (Blood slower):")
        for l in losses:
            print(f"- {l}")
    else:
        print("No losses recorded against Python or sqlite3 on these workloads.")
    print(f"\nwrote bench/results.json at {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")


if __name__ == "__main__":
    main()
