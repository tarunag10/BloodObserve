# BloodObserve architecture

BloodObserve is one pure engine (`engine/*.blood`, namespace `blood_observe`) with two shells: a CLI
(`main.blood`) and an `http.App` layer (`server.blood`) serving the JSON API and the inline dashboard
(`web_ui.blood`). The engine has no effects: it takes bytes and values, returns values and bytes, and
is fully testable under `blood test --engine vm` (apart from the 1M-event step budget).

## Engine modules

| file | role |
| --- | --- |
| `engine/types.blood` | `Event { ts_ns: u64, level: u8, service: str, message: str, latency_ms: u32, status: u16, attrs: str }`, level mapping (trace=0 … fatal=5), tokenizer (ASCII alnum runs, lowercased, len ≥ 2), UTF-8 truncation, bounds (`BLOCK_EVENTS=1024`, `MAX_BATCH_EVENTS=100_000`, `MAX_MESSAGE_BYTES=4096`, `MAX_ATTRS_BYTES=1024`), `sanitize_event`. |
| `engine/codec.blood` | LEB128 varint push/read on `std.bytes.Bytes` / `std.bytes.Reader`, ZigZag signed varints via `std.bind.zigzag/unzigzag`, length-prefixed strings, Gorilla-style delta-of-delta timestamp encoder/decoder, ZigZag u32/u16 column readers. |
| `engine/block.blood` | `encode_block(events) -> EncodedBlock` and `decode_light` / `decode_full` column decoders. |
| `engine/segment.blood` | `build_segment(id, blocks) -> Vec<u8>` (file image) and `Segment.decode(id, bytes)` (parses footer only), `BlockMeta`, `TermIndex`, binary search over the term dictionary. |
| `engine/store.blood` | `Store`: segments + pending events + current blocks, `add`, `add_all`, `flush_block`, `seal`, `load_segment`, `prune_oldest`, `stats`, `candidates`, and the query surface: `query`, `count`, `agg`, `group_by`, `histogram`, `top_services`, `all_events`. |
| `engine/query.blood` | `Query` struct and defaults, `Agg`/`Group`/`Bucket`/`NamedCount`, exact `percentile` (nearest-rank), `agg_of`, `query_terms`, block-local `text_candidates` (intersection of sorted posting lists), `filter_ids` (ts range → level range → service set → min latency), `group_key`, count-desc group ordering. |
| `engine/gen.blood` | deterministic synthetic generator: xorshift64* state, fixed seed `0x9e3779b97f4a7c15`, monotonic timestamps (2..39 ms steps), weighted levels, 4 Zipf-ish services, 24 message templates (half with `id=<0..996>` suffixes), 3% latency spikes, statuses and attrs. |

## Block format (`engine/block.blood`)

Header (20 bytes): `count u32 | min_ts u64 | max_ts u64`, little-endian. Then 8 sections, each framed
by a `u32` byte length so decoders can skip whole columns (`decode_light` skips status, messages,
attrs):

| # | section | encoding |
| --- | --- | --- |
| 0 | timestamps | first value `u64 LE`; for `i ≥ 1`, ZigZag varint of `((ts[i]-ts[i-1]) - (ts[i-1]-ts[i-2]))` computed with wrapping i64 arithmetic (`ts[i].wrapping_sub(ts[i-1]).to_i64()`). Equal timestamps, decreasing and arbitrary out-of-order sequences round-trip exactly; a sorted regular stream costs one byte per value after the first delta. |
| 1 | levels | `count` raw `u8` bytes |
| 2 | latency_ms | `count` ZigZag varints |
| 3 | status | `count` ZigZag varints |
| 4 | service | dictionary: varint count, length-prefixed strings, then `count` varint ids |
| 5 | message | dictionary: varint count, length-prefixed strings, then `count` varint ids (repeated messages stored once, unique messages stored once as raw strings) |
| 6 | attrs | dictionary + varint ids |
| 7 | terms | sorted unique term count varint; per term: string, posting count varint, delta-varint event ids (ascending). This is the per-block inverted index. |

`EncodedBlock` also carries `count`, `min_ts`, `max_ts`, `raw_bytes` (logical uncompressed size: 17
bytes fixed per event + string byte lengths) and the sorted `terms` list used to build the segment
term index.

## Segment file format (`seg-<id>.bos`)

```
offset 0   "BOS1" | version u32 = 1 | block_count u32                   (12 bytes)
           blocks: concatenated EncodedBlocks (each self-framed; offsets recorded in the footer)
footer_off footer:
             block_count u32 | events u64 | raw_bytes u64 | min_ts u64 | max_ts u64
             block table: block_count * (offset u64, len u32, count u32, min_ts u64, max_ts u64)
             term_count u32
             terms (sorted): string, count varint, delta-varint block ids
tail       footer_off u64 | footer_len u32 | "BOSF"                       (16 bytes)
```

Loading (`Segment.decode`) validates the header magic, reads the 16-byte trailer, parses the block
table and the term index, and leaves blocks encoded in `bytes` (they are decoded per query on
demand). `Store.load_segment` adds a parsed segment to the in-memory list and updates totals;
`load_store` (in `main.blood`, uses `std.sys.Fs`) lists `seg-*.bos` names, parses ids, sorts and
loads ascending. `Store.seal` builds a segment from the accumulated blocks, assigns `next_id`, and
the CLI/server writes it with `write_atomic`; failures to parse a segment are skipped rather than
trapping.

## Query pipeline

1. `query_terms(text)` tokenises and dedupes (lowercased, len ≥ 2).
2. `Store.candidates` visits each segment: skip if `seg.max_ts < from_ns || seg.min_ts > to_ns`; for
   each block skip if its footer `[min_ts, max_ts]` misses `[from_ns, to_ns]`; for text queries, every
   term must be present in the segment term index for that block id (binary search term → posting
   list, then binary search the block id). Only surviving blocks are decoded.
3. `decode_light` decodes ts, levels, latency, service dict + ids and the block term postings.
   `decode_full` additionally decodes status, messages and attrs (used by `Store.query` and by
   round-trip tests / `decode_ns` in `bench`).
4. `filter_ids`: service set → dictionary-id membership table; text terms → intersect the block's
   sorted posting lists to get candidate event ids (all ids when text is empty); then per candidate:
   ts ∈ `[from_ms*1e6, to_ms*1e6]`, level ∈ `[levels_min, levels_max]`, service allowed, latency ≥
   `min_latency`. `from_ms = 0` / `to_ms = 0` mean unbounded.
5. Aggregation: matched latencies are collected, `sort_unstable()`, and `percentile` is exact
   nearest-rank (`index = ceil(p/100 * n) - 1`, clamped). `group_by` maps rows to keys (service; level
   name; `(ts_ms / 60000) * 60000` as decimal ms for minute) and aggregates each group; groups sort
   count-descending, key-ascending. `histogram` buckets rows by `(ts_ms / bucket_ms) * bucket_ms`,
   emits aligned buckets across the matched range (capped at 4096 span buckets, otherwise only
   non-empty), each with count and exact p95.

Complexity per query: O(candidate blocks × block decode + matched rows) and O(m log m) sorting for
exact percentiles.

## CLI and server shells

`main.blood`: `run()` dispatches on `std.os.args()` under `provide { std.sys.Host }`. `load_store`
and `write_segment` are the only persistence code; `EventIn` is an optional-field `@derive(std.Json)`
struct (`ts_ms`, `level`, `service`, `message`, `latency_ms`, `status`, `attrs`) converted by
`event_from_in` (`ts_ns = ms * 1_000_000`, missing level → info). `query_from_args` builds the query
struct from `--from-ms/--to-ms/--service (repeatable)/--min-level/--max-level/--text/--min-latency/--limit`.
`cmd_bench` generates or parses the corpus, times encode (`Store.add_all` + `seal`), full decode,
the 5 fixed queries (`bench_queries`) with `--reps` repetitions and p50/p95 via nearest-rank, and
group-by-service aggregation, then prints one JSON object.

`server.blood`: `routes()` lists 7 endpoints; `App(data_dir)` is an `http.App` layer holding
`state: Shared<Mutex<Store>>` created by `make_state(data_dir)` → `init_store(data_dir)` (loads
segments; if empty seeds `gen_events(5000)` and persists a segment; sets `Store.started_ns`).
`dispatch` matches `req.route_id()`: 0 `/`, 1 health, 2 stats (aggregate p50/p95/p99, error count
via `levels_min=4`, last timestamp), 3 ingest, 4 query, 5 agg, 6 histogram. Ingest parses a JSON
array (`std.json.decode<Vec<EventIn>>`) or JSONL lines, enforces 100k events / 32 MiB, adds under the
mutex, seals and writes the segment, returns `{accepted, bytes, ms, segments}`. Query/agg/histogram
decode a `QueryIn` with optional fields (defaults from `Query.all`, limit clamped 1..1000) and
validate ranges/levels/group_by → 400. Stats and query responses include timing in ms.

`web_ui.blood`: `INDEX_HTML` is a raw string served at `/`; plain CSS + JS, `fetch` only, values set
with `textContent`. It polls `/api/stats`, `/api/agg`, `/api/histogram` (60 s buckets, canvas bars +
p95 line) and `/api/query` every 5 s when auto-refresh is on.

## Testing strategy

- `engine/codec.blood`, `engine/block.blood`, `engine/segment.blood`, `engine/query.blood`,
  `engine/store.blood`, `engine/gen.blood` hold focused unit tests next to the code (varint bounds,
  ZigZag, delta-of-delta equal/decreasing/out-of-order, block round trip, compression, term postings,
  truncated decodes, segment footer, nearest-rank, group keys, store smoke, range/min-latency).
- `engine_tests.blood` differential tests: term-index pruning equals brute force (4000 events), row
  filters equal brute force (2500 events), aggregations equal a naive reference, persistence round
  trip through segment bytes, prune-oldest totals, 1M-event block round trip.
- `server_tests.blood` drives the `App` layer with `http.call` (port-free, in-memory `App("")`):
  dashboard HTML, seeded health/stats, query/agg/histogram, array + JSONL ingest, and 400 cases.

## Benchmark methodology

`bench/bench.py` generates `bench/corpus.jsonl` once via `./app gen 200000`, then runs three engines
(`./app bench 200000 --file …`, `bench/baseline.py`, `bench/sqlite_baseline.py`) 3 times each,
asserts the result signatures match (counts, p95 value, group count), computes medians, writes
`bench/results.json` and prints markdown. The Python baseline implements the same byte layout (it
produces byte-identical segment images — `encode_bytes` matches Blood) and the same query
algorithms; sqlite3 uses an in-memory table with an index on `(ts_ms, service)`. All timings are
median of 3 runs; query numbers are the per-run nearest-rank p50/p95 over 7 repetitions, then the
median over runs.
