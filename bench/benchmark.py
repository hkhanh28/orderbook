"""Benchmark for OrderBook (stdlib only).

Run from the repository root after `pip install -e .`:

    python bench/benchmark.py

Generates 1M valid operations up front (not timed), measures throughput in one
run, then per-op latency in a second run so timer overhead doesn't affect the
throughput number, then compares ReferenceBook and OrderBook on the first 20k
ops. Writes bench/RESULTS.md.
"""

from __future__ import annotations

import datetime
import gc
import platform
import random
import sys
import time
from pathlib import Path

from orderbook.engine import OrderBook, Side
from orderbook.reference import ReferenceBook

SEED = 20261122
N_OPS = 1_000_000
N_REF = 20_000
START_MID = 10_000  # in ticks
# A limit is placed OFFSET ticks behind the mid on its own side (buy below, sell above).
# A negative offset is through the mid, so those orders usually cross.
MIN_OFFSET, MAX_OFFSET = -2, 10
MAX_MARKET_QTY = 5  # larger market orders drain the book; with 5 it holds ~1,700 orders
DRIFT_PROB = 0.01  # chance per op that the mid moves by one tick
COMMAND = "python bench/benchmark.py"
RESULTS = Path(__file__).resolve().parent / "RESULTS.md"

LIMIT, MARKET, CANCEL = "limit", "market", "cancel"


def generate_ops(seed: int, n: int) -> tuple[list[tuple], dict[str, int]]:
    """Build a valid op stream. A shadow OrderBook tells us which ids are still live,
    so that most cancels hit live orders. Generation is never timed."""
    rng = random.Random(seed)
    shadow = OrderBook()
    sizes: list[int] = []
    ops: list[tuple] = []
    candidates: list[int] = []  # ids that rested at some point (may since have died)
    next_id = 1
    mid = START_MID
    for _ in range(n):
        if rng.random() < DRIFT_PROB:
            mid += rng.choice((-1, 1))
        side = Side.BUY if rng.random() < 0.5 else Side.SELL
        r = rng.random()
        if r < 0.55:
            offset = rng.randint(MIN_OFFSET, MAX_OFFSET)
            price = mid - offset if side is Side.BUY else mid + offset
            op = (LIMIT, next_id, side, price, rng.randint(1, 10))
            next_id += 1
            if shadow.add_limit(*op[1:]).resting_qty > 0:
                candidates.append(op[1])
        elif r < 0.85:
            op = (CANCEL, _cancel_target(rng, shadow, candidates, next_id))
            shadow.cancel(op[1])
        else:
            op = (MARKET, next_id, side, rng.randint(1, MAX_MARKET_QTY))
            next_id += 1
            shadow.add_market(*op[1:])
        ops.append(op)
        sizes.append(len(shadow))
    final = {
        "resting_orders": len(shadow),
        "levels": sum(map(len, shadow.depth(n))),
        "mean_resting": sum(sizes) // len(sizes),
        "max_resting": max(sizes),
    }
    return ops, final


def _cancel_target(rng: random.Random, book: OrderBook, candidates: list[int], next_id: int) -> int:
    if rng.random() < 0.1 or not candidates:
        return rng.randint(1, next_id + 1_000)  # usually dead, sometimes unknown or live
    while candidates:
        i = rng.randrange(len(candidates))
        oid = candidates[i]
        candidates[i] = candidates[-1]  # O(1) swap-remove
        candidates.pop()
        if oid in book._index:
            return oid
    return next_id + 1_000


def run_ops(book: OrderBook | ReferenceBook, ops: list[tuple]) -> None:
    add_limit, add_market, cancel = book.add_limit, book.add_market, book.cancel
    for op in ops:
        kind = op[0]
        if kind == LIMIT:
            add_limit(op[1], op[2], op[3], op[4])
        elif kind == CANCEL:
            cancel(op[1])
        else:
            add_market(op[1], op[2], op[3])


def throughput(book: OrderBook | ReferenceBook, ops: list[tuple]) -> float:
    gc.collect()
    start = time.perf_counter()
    run_ops(book, ops)
    return len(ops) / (time.perf_counter() - start)


def latencies(ops: list[tuple]) -> dict[str, list[int]]:
    book = OrderBook()
    methods = {LIMIT: book.add_limit, MARKET: book.add_market, CANCEL: book.cancel}
    samples: dict[str, list[int]] = {LIMIT: [], MARKET: [], CANCEL: []}
    now = time.perf_counter_ns
    gc.collect()
    for op in ops:
        fn = methods[op[0]]
        args = op[1:]
        t0 = now()
        fn(*args)
        samples[op[0]].append(now() - t0)
    return samples


def timer_overhead_ns(n: int = 100_000) -> int:
    now = time.perf_counter_ns
    deltas = []
    for _ in range(n):
        t0 = now()
        deltas.append(now() - t0)
    return percentile(sorted(deltas), 50)


def percentile(sorted_values: list[int], pct: float) -> int:
    """Nearest-rank percentile of an already sorted list."""
    rank = max(1, -(-len(sorted_values) * pct // 100))  # ceil(n * pct / 100)
    return sorted_values[int(rank) - 1]


def cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def main() -> None:
    machine = {
        "Python": sys.version.split()[0] + f" ({platform.python_implementation()})",
        "Platform": platform.platform(),
        "CPU": cpu_model(),
        "Date": datetime.date.today().isoformat(),
    }
    for k, v in machine.items():
        print(f"{k}: {v}")

    t0 = time.perf_counter()
    ops, final = generate_ops(SEED, N_OPS)
    counts = {k: sum(1 for op in ops if op[0] == k) for k in (LIMIT, CANCEL, MARKET)}
    print(f"generated {len(ops):,} ops in {time.perf_counter() - t0:.1f}s: {counts}")
    print(
        f"book at end: {final['resting_orders']} resting orders on {final['levels']} levels; "
        f"mean {final['mean_resting']}, max {final['max_resting']} during the run"
    )

    tput = throughput(OrderBook(), ops)
    print(f"throughput: {tput:,.0f} ops/s")

    samples = latencies(ops)
    overhead = timer_overhead_ns()
    rows = []
    for name, values in [("all", [v for s in samples.values() for v in s])] + list(samples.items()):
        values.sort()
        row = (name, len(values), *(percentile(values, p) for p in (50, 99, 99.9)))
        rows.append(row)
        print(f"latency {name:>6}: n={row[1]:,} p50={row[2]}ns p99={row[3]}ns p99.9={row[4]}ns")
    print(f"timer overhead (median of back-to-back perf_counter_ns): {overhead}ns")

    head = ops[:N_REF]
    ref_tput = throughput(ReferenceBook(), head)
    eng_tput = throughput(OrderBook(), head)
    speedup = eng_tput / ref_tput
    print(
        f"first {N_REF:,} ops: reference {ref_tput:,.0f} ops/s, "
        f"engine {eng_tput:,.0f} ops/s, speedup {speedup:.1f}x"
    )

    write_results(machine, counts, final, tput, rows, overhead, ref_tput, eng_tput, speedup)
    print(f"wrote {RESULTS}")


def write_results(
    machine: dict[str, str],
    counts: dict[str, int],
    final: dict[str, int],
    tput: float,
    rows: list[tuple[str, int, int, int, int]],
    overhead: int,
    ref_tput: float,
    eng_tput: float,
    speedup: float,
) -> None:
    lines = [
        "# Benchmark results",
        "",
        "Generated by `bench/benchmark.py`.",
        "",
        f"**Command:** `{COMMAND}` (from the repository root)",
        "",
        "## Machine",
        "",
        "| | |",
        "|---|---|",
        *(f"| {k} | {v} |" for k, v in machine.items()),
        "",
        "## Workload",
        "",
        f"- Seed `{SEED}`, {N_OPS:,} operations generated up front (generation not timed).",
        f"- Mix: {counts[LIMIT]:,} limit / {counts[CANCEL]:,} cancel / {counts[MARKET]:,} market.",
        f"- Mid starts at {START_MID} ticks and moves one tick with probability {DRIFT_PROB} "
        "per op.",
        f"- A limit is placed {MIN_OFFSET}…{MAX_OFFSET} ticks behind the mid on its own side "
        "(negative = through the mid, so it usually crosses). Limit qty 1–10, market qty "
        f"1–{MAX_MARKET_QTY}.",
        "- About 90% of cancels target a live order; the rest hit random ids (mostly dead).",
        "- Only valid operations: invalid/duplicate ops are excluded from the benchmark "
        "(they are covered by the tests).",
        f"- Book size during the run: mean {final['mean_resting']:,}, max "
        f"{final['max_resting']:,} resting orders; at the end {final['resting_orders']:,} "
        f"orders on {final['levels']:,} price levels.",
        "",
        "## Throughput",
        "",
        "| Engine | Ops | Throughput |",
        "|---|---:|---:|",
        f"| `OrderBook` | {N_OPS:,} | **{tput:,.0f} ops/s** |",
        "",
        "## Latency per operation (`perf_counter_ns`, every op timed, separate run)",
        "",
        "| Op type | Count | p50 | p99 | p99.9 |",
        "|---|---:|---:|---:|---:|",
        *(f"| {n} | {c:,} | {a:,} ns | {b:,} ns | {d:,} ns |" for n, c, a, b, d in rows),
        "",
        f"Timer overhead (median of two back-to-back `perf_counter_ns` calls): {overhead} ns. "
        "It is included in the latencies above.",
        "",
        f"## Reference comparison (same first {N_REF:,} ops)",
        "",
        "| Implementation | Throughput |",
        "|---|---:|",
        f"| `ReferenceBook` (plain lists) | {ref_tput:,.0f} ops/s |",
        f"| `OrderBook` | {eng_tput:,.0f} ops/s |",
        f"| **Speedup** | **{speedup:.1f}×** |",
        "",
    ]
    RESULTS.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
