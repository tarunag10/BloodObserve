#!/usr/bin/env python3
"""Same-algorithm pure-Python baseline for BloodObserve.

Reads the generated corpus (bench/corpus.jsonl, produced by `bloodobserve gen 200000`), encodes
1024-event columnar blocks with the *same* byte layout as engine/block.blood:

  header : count u32 | min_ts u64 | max_ts u64 (little endian)
  sections (each framed by a u32 byte length):
    ts       delta-of-delta ZigZag varints (first value u64 LE, then a ZigZag varint of the
             delta of delta, wrapping i64 arithmetic)
    levels   raw u8 bytes
    latency  ZigZag varints
    status   ZigZag varints
    service  dictionary: count varint, length-prefixed strings, then count varint ids
    message  dictionary: count varint, length-prefixed strings, then count varint ids
    attrs    dictionary: count varint, length-prefixed strings, then count varint ids
    terms    sorted term dictionary + delta-varint posting lists (per-block inverted index)

and a segment = 12-byte header + blocks + footer (block table + term -> block ids) + 16-byte
trailer. Queries prune blocks by footer ts range and term postings, decode only the light
columns from the encoded bytes, and answer the same 5 fixed queries as `bloodobserve bench`.
All percentiles are exact nearest-rank over sorted latencies.

Run: python3 bench/baseline.py bench/corpus.jsonl [--reps 7]
Prints the same JSON shape as `bloodobserve bench --file`.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import time

MASK = (1 << 64) - 1
BLOCK_EVENTS = 1024
TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
LEVEL_NAMES = ["trace", "debug", "info", "warn", "error", "fatal"]
LEVEL_INT = {name: i for i, name in enumerate(LEVEL_NAMES)}


def to_i64(x: int) -> int:
    x &= MASK
    return x - (1 << 64) if x >= (1 << 63) else x


def zigzag(x: int) -> int:
    return ((x << 1) ^ (x >> 63)) & MASK


def unzigzag(u: int) -> int:
    return (u >> 1) ^ -(u & 1)


def put_varint(out: bytearray, x: int) -> None:
    while x >= 128:
        out.append((x & 127) | 128)
        x >>= 7
    out.append(x)


def put_svarint(out: bytearray, x: int) -> None:
    put_varint(out, zigzag(x))


def put_str(out: bytearray, s: str) -> None:
    b = s.encode("utf-8")
    put_varint(out, len(b))
    out += b


class Rd:
    __slots__ = ("d", "at")

    def __init__(self, data: bytes, at: int = 0):
        self.d = data
        self.at = at

    def varint(self) -> int:
        v = 0
        shift = 0
        d = self.d
        at = self.at
        while True:
            b = d[at]
            at += 1
            v |= (b & 127) << shift
            if b < 128:
                self.at = at
                return v
            shift += 7

    def svarint(self) -> int:
        return unzigzag(self.varint())

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.d, self.at)[0]
        self.at += 4
        return v

    def u64(self) -> int:
        v = struct.unpack_from("<Q", self.d, self.at)[0]
        self.at += 8
        return v

    def string(self) -> str:
        n = self.varint()
        b = self.d[self.at:self.at + n]
        self.at += n
        return b.decode("utf-8", "replace")

    def take(self, n: int) -> bytes:
        b = self.d[self.at:self.at + n]
        self.at += n
        return b


def tokenize(text: str) -> list[str]:
    """Same rule as engine/types.blood: ASCII alnum runs, lowercased, min length 2."""
    return [t for t in (m.lower() for m in TOKEN_RE.findall(text)) if len(t) >= 2]


def encode_timestamps(out: bytearray, values: list[int]) -> None:
    out += struct.pack("<Q", values[0])
    prev = values[0]
    prev_delta = 0
    for cur in values[1:]:
        delta = to_i64((cur - prev) & MASK)
        dod = to_i64((delta - prev_delta) & MASK)
        put_svarint(out, dod)
        prev_delta = delta
        prev = cur


def decode_timestamps(rd: Rd, count: int) -> list[int]:
    first = rd.u64()
    out = [first]
    prev = first
    prev_delta = 0
    for _ in range(1, count):
        dod = rd.svarint()
        delta = to_i64((prev_delta + dod) & MASK)
        cur = (prev + delta) & MASK
        out.append(cur)
        prev_delta = delta
        prev = cur
    return out


def make_dict(values: list[str]) -> tuple[list[str], list[int]]:
    ids: dict[str, int] = {}
    table: list[str] = []
    out: list[int] = []
    for v in values:
        i = ids.get(v)
        if i is None:
            i = len(table)
            ids[v] = i
            table.append(v)
        out.append(i)
    return table, out


def encode_block(events: list[tuple]) -> tuple[bytes, int, int, int, int, list[str]]:
    """events: list of (ts_ns, level, service, message, latency_ms, status, attrs)."""
    n = len(events)
    ts = [e[0] for e in events]
    min_ts = min(ts)
    max_ts = max(ts)
    raw_bytes = sum(17 + len(e[2]) + len(e[3]) + len(e[6]) for e in events)

    ts_sec = bytearray()
    encode_timestamps(ts_sec, ts)
    lv_sec = bytearray(e[1] for e in events)
    lat_sec = bytearray()
    for e in events:
        put_svarint(lat_sec, e[4])
    st_sec = bytearray()
    for e in events:
        put_svarint(st_sec, e[5])
    svc_table, svc_ids = make_dict([e[2] for e in events])
    svc_sec = bytearray()
    put_varint(svc_sec, len(svc_table))
    for s in svc_table:
        put_str(svc_sec, s)
    for i in svc_ids:
        put_varint(svc_sec, i)
    msg_table, msg_ids = make_dict([e[3] for e in events])
    msg_sec = bytearray()
    put_varint(msg_sec, len(msg_table))
    for m in msg_table:
        put_str(msg_sec, m)
    for i in msg_ids:
        put_varint(msg_sec, i)
    attrs_table, attrs_ids = make_dict([e[6] for e in events])
    attrs_sec = bytearray()
    put_varint(attrs_sec, len(attrs_table))
    for a in attrs_table:
        put_str(attrs_sec, a)
    for i in attrs_ids:
        put_varint(attrs_sec, i)

    # per-block inverted index: term -> event ids (ascending, delta varints)
    postings: dict[str, list[int]] = {}
    for i, e in enumerate(events):
        seen = []
        for t in tokenize(e[3]):
            if t in seen:
                continue
            seen.append(t)
            lst = postings.get(t)
            if lst is None:
                postings[t] = [i]
            elif lst[-1] != i:
                lst.append(i)
    terms = sorted(postings)
    term_sec = bytearray()
    put_varint(term_sec, len(terms))
    for t in terms:
        put_str(term_sec, t)
        ids = postings[t]
        put_varint(term_sec, len(ids))
        prev = 0
        for j, ev_id in enumerate(ids):
            put_varint(term_sec, ev_id if j == 0 else ev_id - prev)
            prev = ev_id

    out = bytearray()
    out += struct.pack("<IQQ", n, min_ts, max_ts)
    for sec in (ts_sec, lv_sec, lat_sec, st_sec, svc_sec, msg_sec, attrs_sec, term_sec):
        out += struct.pack("<I", len(sec))
        out += sec
    return bytes(out), min_ts, max_ts, n, raw_bytes, terms


def encode_segment(blocks: list[tuple]) -> tuple[bytes, list, list, int, int]:
    """blocks: list of encode_block tuples. Returns (segment bytes, block table, term index,
    events, raw_bytes)."""
    out = bytearray()
    out += b"BOS1" + struct.pack("<II", 1, len(blocks))
    table = []
    events = 0
    raw = 0
    min_ts = (1 << 64) - 1
    max_ts = 0
    term_index: dict[str, list[int]] = {}
    for bi, (b, bmin, bmax, cnt, braw, terms) in enumerate(blocks):
        off = len(out)
        out += b
        table.append((off, len(b), cnt, bmin, bmax))
        events += cnt
        raw += braw
        if cnt:
            min_ts = min(min_ts, bmin)
            max_ts = max(max_ts, bmax)
        for t in terms:
            term_index.setdefault(t, []).append(bi)
    if not blocks:
        min_ts = 0
    footer_off = len(out)
    out += struct.pack("<IQQQQ", len(blocks), events, raw, min_ts, max_ts)
    for (off, ln, cnt, bmin, bmax) in table:
        out += struct.pack("<QIIQQ", off, ln, cnt, bmin, bmax)
    keys = sorted(term_index)
    out += struct.pack("<I", len(keys))
    for t in keys:
        put_str(out, t)
        ids = term_index[t]
        put_varint(out, len(ids))
        prev = 0
        for j, b in enumerate(ids):
            put_varint(out, b if j == 0 else b - prev)
            prev = b
    footer_len = len(out) - footer_off
    out += struct.pack("<Q", footer_off) + struct.pack("<I", footer_len) + b"BOSF"
    return bytes(out), table, keys, events, raw


def decode_block_light(data: bytes) -> dict:
    """Decodes the columns a filter/aggregation needs (skips status, messages, attrs)."""
    rd = Rd(data)
    count = rd.u32()
    rd.u64()
    rd.u64()
    sections = []
    for _ in range(8):
        ln = rd.u32()
        sections.append(rd.take(ln))
    ts_rd = Rd(sections[0])
    ts = decode_timestamps(ts_rd, count)
    levels = list(sections[1])
    lat_rd = Rd(sections[2])
    latency = [max(0, lat_rd.svarint()) for _ in range(count)]
    svc_rd = Rd(sections[4])
    nd = svc_rd.varint()
    services = [svc_rd.string() for _ in range(nd)]
    service_ids = [svc_rd.varint() for _ in range(count)]
    term_rd = Rd(sections[7])
    nt = term_rd.varint()
    terms: dict[str, list[int]] = {}
    for _ in range(nt):
        term = term_rd.string()
        np = term_rd.varint()
        ids = []
        prev = 0
        for j in range(np):
            d = term_rd.varint()
            v = d if j == 0 else prev + d
            ids.append(v)
            prev = v
        terms[term] = ids
    return {
        "count": count, "ts": ts, "levels": levels, "latency": latency,
        "services": services, "service_ids": service_ids, "terms": terms,
    }


def decode_block_full(data: bytes) -> list[tuple]:
    """Full decode back into event tuples (used for decode_ns)."""
    rd = Rd(data)
    count = rd.u32()
    rd.u64()
    rd.u64()
    sections = []
    for _ in range(8):
        ln = rd.u32()
        sections.append(rd.take(ln))
    ts_rd = Rd(sections[0])
    ts = decode_timestamps(ts_rd, count)
    levels = list(sections[1])
    lat_rd = Rd(sections[2])
    latency = [max(0, lat_rd.svarint()) for _ in range(count)]
    st_rd = Rd(sections[3])
    status = [max(0, st_rd.svarint()) for _ in range(count)]
    svc_rd = Rd(sections[4])
    nd = svc_rd.varint()
    services = [svc_rd.string() for _ in range(nd)]
    service_ids = [svc_rd.varint() for _ in range(count)]
    msg_rd = Rd(sections[5])
    nm = msg_rd.varint()
    messages = [msg_rd.string() for _ in range(nm)]
    msg_ids = [msg_rd.varint() for _ in range(count)]
    at_rd = Rd(sections[6])
    na = at_rd.varint()
    attrs_table = [at_rd.string() for _ in range(na)]
    attrs_ids = [at_rd.varint() for _ in range(count)]
    out = []
    for i in range(count):
        out.append((ts[i], levels[i], services[service_ids[i]], messages[msg_ids[i]],
                    latency[i], status[i], attrs_table[attrs_ids[i]]))
    return out


def percentile(vals: list[int], p: int) -> int:
    n = len(vals)
    if n == 0:
        return 0
    rank = (p * n + 99) // 100
    if rank < 1:
        rank = 1
    if rank > n:
        rank = n
    return vals[rank - 1]


class Segment:
    """In-memory view of an encoded segment: raw bytes, block table, term index."""

    def __init__(self, raw: bytes, table: list, keys: list[str], events: int, raw_bytes: int,
                 min_ts: int, max_ts: int):
        self.raw = raw
        self.table = table
        self.events = events
        self.raw_bytes = raw_bytes
        self.min_ts = min_ts
        self.max_ts = max_ts
        self.keys = keys
        self.terms: dict[str, list[int]] = {}

    def block_bytes(self, bi: int) -> bytes:
        off, ln, _, _, _ = self.table[bi]
        return self.raw[off:off + ln]


def build_segment(events: list[tuple]) -> Segment:
    blocks = []
    for i in range(0, len(events), BLOCK_EVENTS):
        blocks.append(encode_block(events[i:i + BLOCK_EVENTS]))
    raw, table, keys, n_events, raw_bytes = encode_segment(blocks)
    min_ts = min((b[1] for b in blocks), default=0)
    max_ts = max((b[2] for b in blocks), default=0)
    seg = Segment(raw, table, keys, n_events, raw_bytes, min_ts, max_ts)
    seg.terms = {}
    for bi, b in enumerate(blocks):
        for t in b[5]:
            seg.terms.setdefault(t, []).append(bi)
    return seg


def candidates(seg: Segment, qterms: list[str], from_ns: int, to_ns: int) -> list[int]:
    out = []
    if seg.events and (seg.max_ts < from_ns or seg.min_ts > to_ns):
        return out
    for bi in range(len(seg.table)):
        off, ln, cnt, bmin, bmax = seg.table[bi]
        if cnt == 0:
            continue
        if bmax < from_ns or bmin > to_ns:
            continue
        ok = True
        for t in qterms:
            ids = seg.terms.get(t)
            if ids is None or bi not in ids:
                ok = False
                break
        if ok:
            out.append(bi)
    return out


def filter_ids(cols: dict, q: dict, qterms: list[str], from_ns: int, to_ns: int) -> list[int]:
    services = cols["services"]
    svc_ok = [False] * len(services)
    qs = q.get("services") or []
    if not qs:
        for j in range(len(services)):
            svc_ok[j] = True
    else:
        for j, s in enumerate(services):
            svc_ok[j] = any(s == x for x in qs)
    count = cols["count"]
    if not qterms:
        cand = list(range(count))
    else:
        terms = cols["terms"]
        first = terms.get(qterms[0])
        if first is None:
            cand = []
        else:
            cur = list(first)
            for t in qterms[1:]:
                other = terms.get(t)
                if other is None:
                    cur = []
                    break
                nxt = []
                i = j = 0
                while i < len(cur) and j < len(other):
                    if cur[i] == other[j]:
                        nxt.append(cur[i]); i += 1; j += 1
                    elif cur[i] < other[j]:
                        i += 1
                    else:
                        j += 1
                cur = nxt
                if not cur:
                    break
            cand = cur
    ts = cols["ts"]
    levels = cols["levels"]
    lat = cols["latency"]
    sid = cols["service_ids"]
    lmin = q.get("levels_min", 0)
    lmax = q.get("levels_max", 5)
    min_lat = q.get("min_latency", 0)
    out = []
    for c in cand:
        t = ts[c]
        if t < from_ns or t > to_ns:
            continue
        lv = levels[c]
        if lv < lmin or lv > lmax:
            continue
        if not svc_ok[sid[c]]:
            continue
        if min_lat and lat[c] < min_lat:
            continue
        out.append(c)
    return out


def agg_of(lat: list[int]) -> dict:
    n = len(lat)
    if n == 0:
        return {"count": 0, "sum": 0, "avg": 0.0, "min": 0, "max": 0, "p50": 0, "p95": 0, "p99": 0}
    vals = sorted(lat)
    s = sum(vals)
    return {
        "count": n, "sum": s, "avg": s / n, "min": vals[0], "max": vals[-1],
        "p50": percentile(vals, 50), "p95": percentile(vals, 95), "p99": percentile(vals, 99),
    }


def query_bounds(q: dict) -> tuple[int, int]:
    from_ns = 0 if not q.get("from_ms") else q["from_ms"] * 1_000_000
    to_ns = MASK if not q.get("to_ms") else q["to_ms"] * 1_000_000
    return from_ns, to_ns


def run_count(seg: Segment, q: dict) -> int:
    qterms = list(dict.fromkeys(tokenize(q.get("text", ""))))
    from_ns, to_ns = query_bounds(q)
    total = 0
    for bi in candidates(seg, qterms, from_ns, to_ns):
        cols = decode_block_light(seg.block_bytes(bi))
        total += len(filter_ids(cols, q, qterms, from_ns, to_ns))
    return total


def run_agg(seg: Segment, q: dict) -> dict:
    qterms = list(dict.fromkeys(tokenize(q.get("text", ""))))
    from_ns, to_ns = query_bounds(q)
    lat: list[int] = []
    for bi in candidates(seg, qterms, from_ns, to_ns):
        cols = decode_block_light(seg.block_bytes(bi))
        for c in filter_ids(cols, q, qterms, from_ns, to_ns):
            lat.append(cols["latency"][c])
    return agg_of(lat)


def run_group_by_service(seg: Segment, q: dict) -> list[dict]:
    qterms = list(dict.fromkeys(tokenize(q.get("text", ""))))
    from_ns, to_ns = query_bounds(q)
    groups: dict[str, list[int]] = {}
    for bi in candidates(seg, qterms, from_ns, to_ns):
        cols = decode_block_light(seg.block_bytes(bi))
        services = cols["services"]
        sid = cols["service_ids"]
        lat = cols["latency"]
        for c in filter_ids(cols, q, qterms, from_ns, to_ns):
            key = services[sid[c]]
            lst = groups.get(key)
            if lst is None:
                groups[key] = [lat[c]]
            else:
                lst.append(lat[c])
    out = []
    for key, lat in groups.items():
        a = agg_of(lat)
        out.append({"key": key, "count": a["count"], "avg_ms": a["avg"], "p50_ms": a["p50"],
                    "p95_ms": a["p95"], "p99_ms": a["p99"]})
    out.sort(key=lambda g: (-g["count"], g["key"]))
    return out


def parse_corpus(path: str) -> list[tuple]:
    events = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            e = json.loads(line)
            ts_ms = e.get("ts_ms", 0)
            level = LEVEL_INT.get(e.get("level", "info"), 2)
            events.append((ts_ms * 1_000_000, level, e.get("service", ""), e.get("message", ""),
                           int(e.get("latency_ms", 0)), int(e.get("status", 0)), e.get("attrs", "")))
    return events


def pct_ns(vals: list[int], p: int) -> int:
    return percentile(vals, p)


def bench(corpus: str, reps: int) -> dict:
    t0 = time.perf_counter_ns()
    events = parse_corpus(corpus)
    parse_ns = time.perf_counter_ns() - t0
    n = len(events)
    t1 = time.perf_counter_ns()
    seg = build_segment(events)
    ingest_ns = time.perf_counter_ns() - t1

    td0 = time.perf_counter_ns()
    decoded = 0
    for bi in range(len(seg.table)):
        decoded += len(decode_block_full(seg.block_bytes(bi)))
    decode_ns = time.perf_counter_ns() - td0
    assert decoded == n, (decoded, n)

    first_ms = seg.min_ts // 1_000_000
    last_ms = seg.max_ts // 1_000_000
    span = max(0, last_ms - first_ms)
    queries = [
        ("time_range_count", {"from_ms": first_ms, "to_ms": first_ms + (span * 2) // 5}),
        ("text_timeout", {"text": "timeout"}),
        ("service_api", {"services": ["api"]}),
        ("p95_latency", {}),
        ("group_by_service", {}),
    ]
    qout = []
    for name, q in queries:
        times = []
        count = 0
        value = 0
        for _ in range(reps):
            tq = time.perf_counter_ns()
            if name in ("time_range_count", "text_timeout", "service_api"):
                count = run_count(seg, q)
            elif name == "p95_latency":
                a = run_agg(seg, q)
                count = a["count"]
                value = a["p95"]
            else:
                gs = run_group_by_service(seg, q)
                count = sum(g["count"] for g in gs)
                value = len(gs)
            times.append(time.perf_counter_ns() - tq)
        times.sort()
        qout.append({"name": name, "count": count, "value": value,
                     "p50_ns": pct_ns(times, 50),
                     "p95_ns": percentile(times, 95)})

    agg_times = []
    for _ in range(reps):
        ta = time.perf_counter_ns()
        gs = run_group_by_service(seg, {})
        aggregate_count = sum(g["count"] for g in gs)
        agg_times.append(time.perf_counter_ns() - ta)
    agg_times.sort()

    enc = len(seg.raw)
    rawb = seg.raw_bytes
    elapsed_s = ingest_ns / 1e9
    return {
        "n": n,
        "mode": "file",
        "ingest_ns": ingest_ns,
        "parse_ns": parse_ns,
        "encode_bytes": enc,
        "raw_bytes": rawb,
        "bytes_per_event": enc / n if n else 0.0,
        "compression_ratio": rawb / enc if enc else 0.0,
        "events_per_s": n / elapsed_s if elapsed_s > 0 else 0.0,
        "decode_ns": decode_ns,
        "blocks": len(seg.table),
        "segments": 1,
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
