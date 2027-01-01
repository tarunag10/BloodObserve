# BloodObserve

BloodObserve is a columnar observability store written in [Blood](https://github.com/anomalyco/blood) 0.0.28. It ingests log/metric events into 1024-event columnar blocks (Gorilla-style delta-of-delta timestamps, ZigZag varints, dictionary-encoded service/attrs/message columns, per-block term postings), seals them into `seg-<id>.bos` segment files with a footer block table and a term → block inverted index, and answers structured queries, exact latency aggregations, group-bys and histograms from those encoded blocks. One native binary ships the pure engine, a CLI (`ingest`, `query`, `agg`, `bench`, `gen`, `serve`), an HTTP JSON API and a dark browser dashboard. No Python runtime, no CDN, no build step for the UI.

## Status

Works end-to-end (verified on this host, Blood 0.0.28):

- **Block codec** (`engine/codec.blood`, `engine/block.blood`) — 1024 events per block. Timestamps: first value u64 LE, then a ZigZag varint of `(ts[i]-ts[i-1]) - (ts[i-1]-ts[i-2])` in wrapping i64 arithmetic; round-trips sorted, equal, decreasing and out-of-order timestamps exactly. Levels: raw u8 array. Latency and status: ZigZag varint columns. Service and attrs: per-block dictionaries + varint ids. Message: dictionary of unique strings + varint ids (a dictionary/raw split — repeated messages stored once, unique messages stored once as raw strings) plus a sorted term dictionary with delta-varint posting lists (per-block inverted index). 1,000,000 generated events round-trip field-for-field in the test suite; measured 31.46 bytes/event and 1.60× compression vs the logical size.
- **Segments + index** (`engine/segment.blood`, `engine/store.blood`) — segment = `BOS1` header + concatenated encoded blocks + footer (block table with offset/len/count/min_ts/max_ts, sorted term dictionary with block-id posting lists) + 16-byte trailer (`footer_off`, `footer_len`, `BOSF`). Startup reads each `seg-<id>.bos` footer + blocks from `--data`; `Store.prune_oldest(keep)` drops oldest segments and their totals.
- **Query + aggregation engine** (`engine/query.blood`, `engine/store.blood`) — candidate blocks pruned by footer ts range and term index (every query term must be in the block), rows filtered by ts range, level range, service set, text AND over terms (block postings intersected, then row filters), min latency and limit. `Store.count` exact; `Store.query` returns total match count plus up to `limit` rows; `Store.agg` returns exact count/sum/avg/min/max/p50/p95/p99 latency (nearest-rank over sorted values, no sketch); `Store.group_by` for service | level | minute bucket; `Store.histogram(bucket_ms)` counts + exact p95 per aligned bucket (empty buckets inside the range emitted with count 0); `Store.top_services(k)`.
- **CLI** (`main.blood`) — `ingest <events.jsonl> --data DIR [--keep N]` (batches of at most 100k events, one segment per batch; `--keep N` prunes to the newest N segments and deletes their files), `query --data DIR [--from-ms N --to-ms N --service s --min-level warn --text "err timeout" --min-latency N --limit 50] [--json]`, `agg --data DIR --group-by service|level|minute [--range-ms N] [--top N] [--json]` (markdown table; `--top N` lists top services by count), `bench [n] [--file corpus.jsonl] [--reps 7]`, `gen [n]`, `serve [--port 8121] [--data DIR]`, `help`. Exit codes: 0 ok, 1 I/O, 2 usage.
- **HTTP API + dashboard** (`server.blood`, `web_ui.blood`) — `GET /`, `/api/health`, `/api/stats`; `POST /api/ingest` (JSON array or JSONL), `/api/query`, `/api/agg`, `/api/histogram`. Seeds 5000 synthetic events on first start when empty; every ingest seals a new segment file under `--data`. Dashboard: cards (events, events/s, p95 ms, error %, bytes on disk), canvas histogram of events per minute with a p95 overlay, per-service latency table, filterable live log table, auto-refresh toggle, "load demo data (5k)" button. Inline CSS/JS, no CDN.
- **Tests** — `blood test`: 32 tests, all green (native): codec/varint/delta-of-delta bounds, block round trip + compression + term postings, segment footer/term index, store ingest/seal/query, term-index pruning equals brute force on a 4000-event corpus, service/level/range filters equal brute force, aggregations equal a naive reference, persistence round trip, prune-oldest, 1M-event block round trip, generator determinism, and 8 HTTP tests via `http.call` (dashboard, health/stats, query, agg, histogram, ingest array + JSONL, 400 cases).
- **Benchmark** (`bench/bench.py` → `bench/results.json`) — 200k corpus from `bloodobserve gen 200000`, median of 3 runs: Blood 438 ms to parse+encode (1012k events/s, 31.46 B/event, 1.60×) vs pure-Python same-algorithm baseline 2793 ms (125k events/s) and sqlite3 1435 ms (503k events/s). Query medians beat Python by 39–72× and sqlite3 on 4 of 5 queries; sqlite3 wins Q1 time-range count by 1.3 ms. Counts (and p95 value, group count) are asserted equal across all three engines on every run; Blood and the Python baseline produce byte-identical segments (same `encode_bytes`).

Partial / caveats:

- Compression is modest (1.60× on the generated corpus): whole-message and term dictionaries dominate; there is no level RLE, no float/XOR encoding and no zstd/gzip column compression.
- Blocks keep arrival order; timestamps are not sorted on ingest. Delta-of-delta is computed against the previous raw value so any order round-trips, but out-of-order arrival costs more bytes.
- The wire timestamps are `ts_ms`; the engine stores `ts_ms * 1_000_000` as `ts_ns`, so sub-millisecond precision is not ingested via JSON.
- Segment term index postings are delta-varint block-id lists (sorted, binary-searched), not a packed bitmap; per-row term matching intersects decoded block postings.
- Server is single-process, one mutex around the store; no auth, TLS or retention endpoint. Each ingest seals one segment; there is no write-ahead log or compaction/merge of small segments. `ingest --keep N` retention keeps only the newest N segments (the just-ingested batch counts as one).
- `/api/ingest` treats a bare JSON object body as one JSONL line (all fields optional default to ts 0/info/empty), so an object with unknown keys is accepted as a default event.
- The dashboard's "load demo data" button synthesises 5000 events in JS (client-side) rather than calling the server generator; distributions are similar but not identical bytes.
- `--engine vm`: 23 of 24 engine tests pass; the 1,000,000-event round-trip test exceeds the VM step budget (`step_budget_exceeded`), so run it natively (`blood test`).
- `blood lint` exits 0 with 78 advisory findings (72 `needless_clone`, 4 `manual_for_else`, 2 `unmarked_copy`), not fixed.

Not done yet:

- Bitmap/roaring term postings, block-level latency min/max skipping, SIMD filtering, mmap-backed segments.
- Level RLE, float/XOR columns, general-purpose compression codecs per column.
- Server-side retention flag (CLI `ingest --keep N` is wired; the server keeps every segment).
- WAL/fsync durability, atomic manifest across multiple segment files, segment compaction/merge.
- Text query OR / negation / phrase, regex; attribute key=value indexing.
- Multi-process server, auth, TLS, backpressure/sampling, alerting.
- Sub-millisecond and nanosecond wire timestamps.
- OpenAPI/typed client SDK.

## Quickstart

```sh
export PATH="$HOME/.blood/bin:$PATH"
export BLOOD_CC=$HOME/.local/clang18/bin/clang

blood check                 # ok: check
blood test                  # 32 passed (native)
blood build -o app          # ok: built blood_observe.main -> app

# CLI
./app gen 5000 > /tmp/events.jsonl
./app ingest /tmp/events.jsonl --data /tmp/bo_data
# ingested 5000 events (0 skipped lines) from /tmp/events.jsonl in 11.16 ms; segments written: 1; total events: 5000; encoded bytes: 163916
./app query --data /tmp/bo_data --min-level warn --text timeout --limit 3
# matched 169 events, showing 3, in 1.10 ms
# ts_ms | level | service | latency_ms | status | message
# 1700000000085 | error | worker | 5 | 200 | upstream timeout waiting for response
# ...
./app agg --data /tmp/bo_data --group-by service
# | service | count | avg_ms | p50_ms | p95_ms | p99_ms |
# | --- | --- | --- | --- | --- | --- |
# | api | 2311 | 120.67 | 42 | 79 | 3402 |
# | auth | 1019 | 93.44 | 45 | 79 | 2302 |
# | worker | 955 | 129.28 | 41 | 80 | 3401 |
# | billing | 715 | 108.59 | 41 | 79 | 2900 |
./app query --data /tmp/bo_data --text "db timeout" --limit 2 --json
./app agg --data /tmp/bo_data --group-by minute --range-ms 60000
./app agg --data /tmp/bo_data --top 3           # top services by count
./app ingest /tmp/events.jsonl --data /tmp/bo_data --keep 2   # keep only newest 2 segments
./app bench 200000          # JSON: ingest_ns, encode_bytes, events_per_s, decode_ns, query p50/p95, agg_ns

# HTTP API + dashboard (port 8121; data dir is created and seeded with 5k events)
./app serve --port 8121 --data /tmp/bo_srv
# open http://127.0.0.1:8121/
```

Data lives as `seg-<id>.bos` files under `--data`; deleting the directory starts fresh. The engine keeps segments in memory and writes a new file per ingest batch (atomically via `write_atomic`).

## API reference

| Method | Path | Body / query | Success |
|---|---|---|---|
| GET | `/` | — | `200` HTML dashboard |
| GET | `/api/health` | — | `200 {"ok":true,"service":"bloodobserve","events":n,"version":"0.2.0"}` |
| GET | `/api/stats` | — | `200 {segments,blocks,events,encoded_bytes,raw_bytes,compression_ratio,terms,uptime_ms,events_per_s,p50_ms,p95_ms,p99_ms,error_events,last_event_ms,version}` |
| POST | `/api/ingest` | JSON array of events **or** JSONL lines (≤ 100k events, ≤ 32 MiB) | `200 {"accepted":n,"bytes":n,"ms":x,"segments":n}` |
| POST | `/api/query` | query struct (below) | `200 {"count":total_matches,"ms":x,"rows":[{ts_ms,level,service,message,latency_ms,status,attrs}]}` |
| POST | `/api/agg` | query struct + `group_by`: `service`\|`level`\|`minute` | `200 {"groups":[{"key":"api","count":n,"avg_ms":x,"p50_ms":x,"p95_ms":x,"p99_ms":x}],"ms":x}` |
| POST | `/api/histogram` | query struct + `bucket_ms` (default 60000) | `200 {"buckets":[{"start_ms":..,"count":n,"p95_ms":x}],"bucket_ms":n,"ms":x}` |

Query struct (all fields optional; unknown fields ignored): `from_ms`, `to_ms` (inclusive; 0 = unbounded), `services` (array of strings; empty = all), `levels_min` / `levels_max` (0 trace … 5 fatal; default 0..5), `text` (space-separated terms, all must match), `min_latency` (0 = no filter), `limit` (default 50, clamped 1..1000). Errors are JSON `{"code":"...","message":"..."}`: `400 invalid_json | invalid_range | invalid_levels | invalid_group_by | too_many_events | empty_body`, `413 payload_too_large`.

Curl transcript from this host (`./app serve --port 8121 --data /tmp/bo_final`, fresh directory ⇒ seeded with 5000 events):

```text
$ curl -s http://127.0.0.1:8121/api/health
{"ok":true,"service":"bloodobserve","events":5000,"version":"0.2.0"}

$ curl -s http://127.0.0.1:8121/api/stats
{"segments":1,"blocks":5,"events":5000,"encoded_bytes":163916,"raw_bytes":251338,"compression_ratio":1.5333341467580957,"terms":971,"uptime_ms":10033,"events_per_s":498.35542709060104,"p50_ms":42,"p95_ms":79,"p99_ms":3201,"error_events":380,"last_event_ms":1700000103253,"version":"0.2.0"}

$ curl -s -X POST http://127.0.0.1:8121/api/query -H 'content-type: application/json' \
    -d '{"levels_min":3,"levels_max":5,"text":"db timeout","limit":1}'
{"count":53,"ms":0.761901,"rows":[{"ts_ms":1700000001509,"level":"warn","service":"worker","message":"db connection timeout after retry id=365","latency_ms":26,"status":200,"attrs":"region=eu-west-1"}]}

$ curl -s -X POST http://127.0.0.1:8121/api/agg -H 'content-type: application/json' \
    -d '{"group_by":"service"}'
{"groups":[{"key":"api","count":2311,"avg_ms":120.66767633059281,"p50_ms":42,"p95_ms":79,"p99_ms":3402},{"key":"auth","count":1019,"avg_ms":93.43572129538764,"p50_ms":45,"p95_ms":79,"p99_ms":2302},{"key":"worker","count":955,"avg_ms":129.2785340314136,"p50_ms":41,"p95_ms":80,"p99_ms":3401},{"key":"billing","count":715,"avg_ms":108.59020979020978,"p50_ms":41,"p95_ms":79,"p99_ms":2900}],"ms":0.71536}

$ curl -s -X POST http://127.0.0.1:8121/api/histogram -H 'content-type: application/json' \
    -d '{"bucket_ms":60000}'
{"buckets":[{"start_ms":1699999980000,"count":1930,"p95_ms":79},{"start_ms":1700000040000,"count":2925,"p95_ms":79},{"start_ms":1700000100000,"count":145,"p95_ms":80}],"bucket_ms":60000,"ms":0.585296}

$ curl -s -X POST http://127.0.0.1:8121/api/ingest -H 'content-type: application/json' \
    --data-binary '{"ts_ms":1700000500000,"level":"error","service":"api","message":"curl ingest timeout marker","latency_ms":42,"status":500}'
{"accepted":1,"bytes":123,"ms":0.310178,"segments":1}

$ curl -s -X POST http://127.0.0.1:8121/api/query -H 'content-type: application/json' \
    -d '{"text":"curl ingest","limit":1}'
{"count":1,"ms":0.022341,"rows":[{"ts_ms":1700000500000,"level":"error","service":"api","message":"curl ingest timeout marker","latency_ms":42,"status":500,"attrs":""}]}

$ curl -s http://127.0.0.1:8121/api/stats
{"segments":2,"blocks":6,"events":5001,"encoded_bytes":164189,"raw_bytes":251384,"compression_ratio":1.5310648094573935,"terms":975,"uptime_ms":10177,"events_per_s":491.40218138940753,"p50_ms":42,"p95_ms":79,"p99_ms":3201,"error_events":381,"last_event_ms":1700000500000,"version":"0.2.0"}

$ curl -s -w ' [%{http_code}]' -X POST http://127.0.0.1:8121/api/query -H 'content-type: application/json' -d '{broken'
{"code":"invalid_json","message":"body must be a query object"} [400]

$ curl -s -o /dev/null -w 'HTTP %{http_code} %{content_type} bytes=%{size_download}\n' http://127.0.0.1:8121/
HTTP 200 text/html; charset=utf-8 bytes=20376
```

Restarting the server on the same `--data` directory loads both segment footers (no re-seed): `GET /api/health` → `{"ok":true,"service":"bloodobserve","events":5001,...}`.

## Architecture

```text
  JSONL file / JSON array / synthetic generator (engine/gen.blood, seed 0x9e3779b97f4a7c15)
        │
        ▼
  Store.add ── every 1024 events ──► encode_block ──► EncodedBlock { bytes, count, min_ts, max_ts, raw_bytes, terms }
        │                                ts        first u64 + ZigZag varint delta-of-delta (wrapping i64)
        │                                levels    raw u8 array
        │                                latency   ZigZag varint column
        │                                status    ZigZag varint column
        │                                service   dictionary + varint ids
        │                                message   dictionary of unique strings + varint ids
        │                                attrs     dictionary + varint ids
        │                                terms     sorted term dict + delta-varint event postings
        ▼
  Store.seal ──► Segment (encoded file image, footer parsed into BlockMeta[] + TermIndex[])
        │          seg-<id>.bos = "BOS1" | ver u32 | nblocks u32 | blocks...
        │                          | footer: block table + term -> block-id lists
        │                          | footer_off u64 | footer_len u32 | "BOSF"
        ├──────────────► CLI: write seg-<id>.bos under --data (write_atomic)
        │
        ▼  (on startup: load_store reads seg-*.bos, parses footer only, blocks stay encoded)
  Query engine (engine/query.blood + engine/store.blood)
        │ candidates = blocks whose footer [min_ts,max_ts] overlaps [from,to]
        │              AND that contain every text term in the segment term index
        │ decode_light(block)  → ts, levels, latency, service dict+ids, term postings  (skips text)
        │ decode_full(block)   → + status, messages, attrs  (only for returned rows / round-trip)
        │ filter: ts range → level range → service set → min_latency → text postings intersect
        │ exact aggs: sort matched latencies → nearest-rank p50/p95/p99; group_by service/level/minute
        ▼
  HTTP API (http.App layer in server.blood, Shared<Mutex<Store>>)        Dashboard (web_ui.blood, "/")
        /api/ingest /api/query /api/agg /api/histogram /api/stats        cards + canvas histogram + live logs
```

Details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Benchmark

**Measured on this host** — AMD EPYC Processor (with IBPB), 8 cores, 23.5 GB RAM, Linux-6.8.0-163-generic-x86_64-with-glibc2.39, Blood 0.0.28 (`#de7e0ab5`), Python 3.14.9, sqlite3 3.53.1, 2026-12-31T10:09:03+00:00.

Command: `python3 bench/bench.py --runs 3 --reps 7 --n 200000` (after `blood build -o app`). Corpus: `bench/corpus.jsonl` = 200,000 events from `./app gen 200000` (fixed seed), read from the same file by all three engines. Medians of 3 runs; each query's p50/p95 is a per-run nearest-rank over 7 reps, then median across runs. Blood runs `./app bench 200000 --file bench/corpus.jsonl --reps 7`; the Python baseline (`bench/baseline.py`) implements the same block byte layout, the same segment footer/term index and the same 5 queries; sqlite3 (`bench/sqlite_baseline.py`) loads the same rows into an in-memory table with an index on `(ts_ms, service)` and runs SQL (exact percentiles via `ORDER BY latency_ms LIMIT 1 OFFSET nearest_rank`). Raw runs and host info: `bench/results.json`.

### Ingest + encode (200,000 events)

| engine | parse ms | encode/load ms | total ms | events/s | bytes/event | compression |
| --- | --- | --- | --- | --- | --- | --- |
| Blood (native) | 241.263 | 197.681 | 438.944 | 1,011,731 | 31.46 | 1.60× |
| Python columnar | 1152.293 | 1604.621 | 2793.253 | 124,640 | 31.46 | 1.60× |
| sqlite3 | 1038.334 | 397.524 | 1435.858 | 503,115 | n/a | n/a |

Blood and the Python baseline emit byte-identical segments (`encode_bytes` = 6,291,748; logical uncompressed `raw_bytes` = 10,061,664), which cross-validates the codec implementation. sqlite3's "load ms" is INSERT + `CREATE INDEX idx_ts_service`; its parse ms is `json.loads` per line.

### Query latency, p50 / p95 in ms (median of 3 runs, 7 reps each)

| query | matched | Blood p50 | Blood p95 | Python p50 | Python p95 | sqlite3 p50 | sqlite3 p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Q1 time-range count (first 40% of span) | 79,949 | 5.232 | 5.608 | 311.941 | 326.961 | **3.958** | 4.180 |
| Q2 text term "timeout" count | 25,050 | **11.347** | 12.689 | 817.540 | 869.420 | 28.500 | 31.272 |
| Q3 service = "api" count | 90,004 | **12.782** | 13.561 | 816.392 | 889.825 | 14.693 | 23.212 |
| Q4 exact p95 latency (all events) | 200,000 | **15.639** | 16.530 | 880.647 | 924.754 | 196.933 | 225.253 |
| Q5 group_by service (count/p50/p95/p99) | 200,000 | **23.355** | 26.164 | 905.354 | 957.906 | 880.978 | 1050.454 |

| aggregate | Blood p50 ms | Python p50 ms | sqlite3 p50 ms |
| --- | --- | --- | --- |
| group_by service (whole store) | 24.154 | 876.491 | 856.463 |
| decode all blocks (full round trip) | 32.173 | 706.812 | n/a |

Losses, stated honestly: **sqlite3 beats Blood on Q1** (3.958 ms vs 5.232 ms) because SQLite's B-tree index answers a pure timestamp-range count without decoding columns at all, while Blood decodes the timestamp + level + latency + service + term columns of every overlapping block. On Q3 Blood is ahead of sqlite3 (12.782 ms vs 14.693 ms) because sqlite3 scans for `service = 'api'` (the only index is `(ts_ms, service)` and the query has no ts bound) while Blood decodes 196 blocks. Blood beats the pure-Python same-algorithm baseline on every query (39–72× p50), on parse+encode (8.1× encode only, 6.4× including JSONL parse) and on group-by (36×). Compression is 1.60× — modest, and the main reason is that message/term dictionaries are stored as plain UTF-8 with varint ids; see the roadmap.
## Roadmap

1. Column compression: level RLE, per-column zstd/deflate, float XOR (Gorilla) for latency histograms, message token dictionaries with separator codes.
2. Index structure: roaring bitmaps for term postings, per-block latency/status min/max, zone maps; binary-search ts column for range skips.
3. Server: retention (`--max-segments`), WAL/fsync, segment compaction, concurrent readers, gzip ingest.
4. Query language extensions: OR/negation, phrase (positional postings), attrs key=value index, regex; streaming JSONL results.
5. CLI/SDK: OpenAPI schema, typed client, `--watch` tail ingest, Prometheus exposition endpoint.
6. SIMD filters (vectorized level/service/ts comparisons), mmap-backed segments, zero-copy decode.

## Blood fleet

Part of the [BloodWorks](https://github.com/tarunag10/BloodWorks) Blood fleet — hub README, [catalog](https://github.com/tarunag10/BloodWorks/blob/main/catalog.json) and the generated [verification ledger](https://github.com/tarunag10/BloodWorks/blob/main/docs/FLEET_VERIFICATION.md).

<details>
<summary>All 30 Blood repositories</summary>

- [BloodWorks](https://github.com/tarunag10/BloodWorks) — hub: catalog, ledger, shared packages
- [Blood-AI-Switchboard](https://github.com/tarunag10/Blood-AI-Switchboard)
- [BloodAPI](https://github.com/tarunag10/BloodAPI)
- [BloodAgentOS](https://github.com/tarunag10/BloodAgentOS)
- [BloodBenchmark](https://github.com/tarunag10/BloodBenchmark)
- [BloodBrowser](https://github.com/tarunag10/BloodBrowser)
- [BloodBuild](https://github.com/tarunag10/BloodBuild)
- [BloodCache](https://github.com/tarunag10/BloodCache)
- [BloodCode](https://github.com/tarunag10/BloodCode)
- [BloodContextForge](https://github.com/tarunag10/BloodContextForge)
- [BloodContract](https://github.com/tarunag10/BloodContract)
- [BloodDB](https://github.com/tarunag10/BloodDB)
- [BloodDeploy](https://github.com/tarunag10/BloodDeploy)
- [BloodDocument](https://github.com/tarunag10/BloodDocument)
- [BloodDrive](https://github.com/tarunag10/BloodDrive)
- [BloodEvidence](https://github.com/tarunag10/BloodEvidence)
- [BloodFlow](https://github.com/tarunag10/BloodFlow)
- [BloodGit](https://github.com/tarunag10/BloodGit)
- [BloodInference](https://github.com/tarunag10/BloodInference)
- [BloodLegalLint](https://github.com/tarunag10/BloodLegalLint)
- [BloodObserve](https://github.com/tarunag10/BloodObserve)
- [BloodQueue](https://github.com/tarunag10/BloodQueue)
- [BloodReason](https://github.com/tarunag10/BloodReason)
- [BloodRegulatory](https://github.com/tarunag10/BloodRegulatory)
- [BloodResearch](https://github.com/tarunag10/BloodResearch)
- [BloodStudio](https://github.com/tarunag10/BloodStudio)
- [BloodTerminal](https://github.com/tarunag10/BloodTerminal)
- [BloodTest](https://github.com/tarunag10/BloodTest)
- [BloodTransaction](https://github.com/tarunag10/BloodTransaction)
- [BloodVector](https://github.com/tarunag10/BloodVector)

</details>

## License

MIT — see [LICENSE](LICENSE). Part of the BloodWorks fleet.


## Landing page and Vercel deployment

`site/index.html` is a self-contained static landing page for this project (inline CSS/JS, one
`screenshot.png`, no external fonts or CDNs). `vercel.json` at the repo root points at it.

**Vercel dashboard:** import this repository → Framework Preset **Other** → Root Directory `./` →
Build Command *(leave empty)* → Output Directory `site` → Deploy. The page is served at `/`.

**Vercel CLI:**

```sh
npm i -g vercel
vercel login
vercel --prod
```

**From CI or another agent with a token** (never commit the token):

```sh
VERCEL_TOKEN="$VERCEL_TOKEN" npx vercel --prod --yes
```
