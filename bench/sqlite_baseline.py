#!/usr/bin/env python3
"""sqlite3 "mature C ceiling" baseline for BloodObserve.

Loads the same corpus (bench/corpus.jsonl) into an in-memory sqlite3 table with an index on
(ts_ms, service) and answers the same 5 benchmark queries in SQL. Exact percentiles are computed
with ORDER BY latency_ms LIMIT 1 OFFSET <nearest-rank index>, i.e. the mature C engine does the
sorting; Python only reads one integer back.

Run: python3 bench/sqlite_baseline.py bench/corpus.jsonl [--reps 7]
Prints JSON shaped like the Blood/Python benchmark output.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time

LEVEL_NAMES = ["trace", "debug", "info", "warn", "error", "fatal"]
LEVEL_INT = {name: i for i, name in enumerate(LEVEL_NAMES)}


def pct_ns(vals: list[int], p: int) -> int:
    n = len(vals)
    if n == 0:
        return 0
    rank = max(1, min(n, (p * n + 99) // 100))
    return vals[rank - 1]


def nearest_rank(p: int, n: int) -> int:
    if n == 0:
        return 0
    rank = (p * n + 99) // 100
    rank = max(1, min(n, rank))
    return rank - 1


def load(corpus: str) -> tuple[sqlite3.Connection, int, int, int]:
    t0 = time.perf_counter_ns()
    rows = []
    with open(corpus, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            e = json.loads(line)
            rows.append((int(e.get("ts_ms", 0)), LEVEL_INT.get(e.get("level", "info"), 2),
                         e.get("service", ""), e.get("message", ""), int(e.get("latency_ms", 0)),
                         int(e.get("status", 0)), e.get("attrs", "")))
    parse_ns = time.perf_counter_ns() - t0
    t1 = time.perf_counter_ns()
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE events (ts_ms INTEGER, level INTEGER, service TEXT, message TEXT, "
                "latency_ms INTEGER, status INTEGER, attrs TEXT)")
    con.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?)", rows)
    con.execute("CREATE INDEX idx_ts_service ON events (ts_ms, service)")
    ingest_ns = time.perf_counter_ns() - t1
    return con, parse_ns, ingest_ns, len(rows)


def q_time_range(con: sqlite3.Connection, lo: int, hi: int) -> int:
    return con.execute("SELECT COUNT(*) FROM events WHERE ts_ms BETWEEN ? AND ?", (lo, hi)).fetchone()[0]


def q_text(con: sqlite3.Connection) -> int:
    # token-exact for the corpus: the term "timeout" only appears surrounded by spaces
    return con.execute("SELECT COUNT(*) FROM events WHERE message LIKE '% timeout %'").fetchone()[0]


def q_service(con: sqlite3.Connection) -> int:
    return con.execute("SELECT COUNT(*) FROM events WHERE service = 'api'").fetchone()[0]


def q_p95(con: sqlite3.Connection) -> tuple[int, int]:
    n = con.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    if n == 0:
        return 0, 0
    off = nearest_rank(95, n)
    row = con.execute("SELECT latency_ms FROM events ORDER BY latency_ms LIMIT 1 OFFSET ?", (off,)).fetchone()
    return n, row[0] if row else 0


def q_group_by(con: sqlite3.Connection) -> list[dict]:
    base = con.execute(
        "SELECT service, COUNT(*), AVG(latency_ms) FROM events GROUP BY service"
    ).fetchall()
    out = []
    for service, count, avg in base:
        if count == 0:
            continue
        pcts = []
        for p in (50, 95, 99):
            off = nearest_rank(p, count)
            row = con.execute(
                "SELECT latency_ms FROM events WHERE service = ? ORDER BY latency_ms LIMIT 1 OFFSET ?",
                (service, off),
            ).fetchone()
            pcts.append(row[0] if row else 0)
        out.append({"key": service, "count": count, "avg_ms": avg,
                    "p50_ms": pcts[0], "p95_ms": pcts[1], "p99_ms": pcts[2]})
    out.sort(key=lambda g: (-g["count"], g["key"]))
    return out


def bench(corpus: str, reps: int) -> dict:
    con, parse_ns, ingest_ns, n = load(corpus)
    lo, hi = con.execute("SELECT MIN(ts_ms), MAX(ts_ms) FROM events").fetchone()
    span = max(0, (hi or 0) - (lo or 0))
    q1 = (lo or 0, (lo or 0) + (span * 2) // 5)

    queries = ["time_range_count", "text_timeout", "service_api", "p95_latency", "group_by_service"]
    qout = []
    for name in queries:
        times = []
        count = 0
        value = 0
        for _ in range(reps):
            t0 = time.perf_counter_ns()
            if name == "time_range_count":
                count = q_time_range(con, q1[0], q1[1])
            elif name == "text_timeout":
                count = q_text(con)
            elif name == "service_api":
                count = q_service(con)
            elif name == "p95_latency":
                count, value = q_p95(con)
            else:
                gs = q_group_by(con)
                count = sum(g["count"] for g in gs)
                value = len(gs)
            times.append(time.perf_counter_ns() - t0)
        times.sort()
        qout.append({"name": name, "count": count, "value": value,
                     "p50_ns": pct_ns(times, 50), "p95_ns": pct_ns(times, 95)})

    agg_times = []
    for _ in range(reps):
        t0 = time.perf_counter_ns()
        gs = q_group_by(con)
        total = sum(g["count"] for g in gs)
        agg_times.append(time.perf_counter_ns() - t0)
    agg_times.sort()

    elapsed_s = ingest_ns / 1e9
    return {
        "n": n,
        "mode": "sqlite3",
        "ingest_ns": ingest_ns,
        "parse_ns": parse_ns,
        "encode_bytes": 0,
        "raw_bytes": 0,
        "bytes_per_event": 0.0,
        "compression_ratio": 0.0,
        "events_per_s": n / elapsed_s if elapsed_s > 0 else 0.0,
        "decode_ns": 0,
        "blocks": 0,
        "segments": 0,
        "queries": qout,
        "agg_ns": pct_ns(agg_times, 50),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("--reps", type=int, default=7)
    args = ap.parse_args()
    print(json.dumps(bench(args.corpus, args.reps)))


if __name__ == "__main__":
    main()
