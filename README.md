# orderbook

[![CI](https://github.com/hkhanh28/orderbook/actions/workflows/ci.yml/badge.svg)](https://github.com/hkhanh28/orderbook/actions/workflows/ci.yml)

A limit order book and matching engine for a single instrument, in pure Python
(standard library only). Price-time priority, limit and market orders, O(1) cancel.

Built to understand how an exchange matches orders, and to try differential testing
against a slow reference implementation.

## What it does

- **Limit orders** match against the opposite side up to their price. The rest of the
  order sits in the book.
- **Market orders** take whatever is available, best price first. Anything left over is
  dropped, never rested.
- **Cancel** in O(1). Unknown, filled or already-cancelled ids return `False`.
- **Price-time priority**: better price first, then first come first served.
- **Trades happen at the resting order's price**, not the incoming order's.
- Prices are integer ticks. Floats and `bool` are rejected, and nothing changes in the
  book when an input is rejected.

```python
from orderbook import OrderBook, Side

book = OrderBook()
book.add_limit(1, Side.SELL, price=101, quantity=5)
r = book.add_limit(2, Side.BUY, price=102, quantity=8)
r.trades       # one trade: 5 @ 101 against order 1
r.resting_qty  # 3, now a bid at 102
book.cancel(2) # True
```

## How it works

Each side of the book is a `dict` from price to a price level, plus a heap of prices to
find the best one quickly. A price level is a `deque` of orders (FIFO) with a running
total. A separate `dict` maps order id to order, so cancel never has to search.

Cancel uses lazy deletion: the order is marked dead and its quantity is removed from the
level total straight away, but it stays in the deque until matching reaches it or its
level is deleted. Empty levels leave a stale price in the heap, which is skipped when it
reaches the top.

| Operation | Cost |
|---|---|
| add limit, existing level, no match | O(1) |
| add limit, new level | O(log H) |
| cancel | O(1) |
| best bid / ask | amortized O(1) |
| each fill | O(1), plus O(log H) per emptied level |

H is the heap size. It can be larger than the number of live levels because of stale
entries. The reasoning behind each choice, the alternatives and the worst cases are in
[DESIGN.md](DESIGN.md).

## Testing

- `tests/test_engine.py`: unit tests for each rule and edge case (partial fills, sweeps
  across levels, FIFO, cancel in the middle of a queue, stale heap entries, bad input),
  run for both the buy and the sell side.
- `tests/test_differential.py`: 200 random seeds × 2,000 operations. Each operation is
  sent to the engine and to `ReferenceBook`, a slow version that keeps plain lists and
  sorts them before each match, so it is easy to check by reading. Results, depth, best prices and size must match
  after every operation, and the engine's internal invariants are checked each time.
- `tests/test_cli.py`: the CLI output is compared byte for byte with a golden file.

```bash
python3 -m venv .venv && source .venv/bin/activate   # Python 3.11+
pip install -e ".[dev]"
python -m pytest -q
python -m orderbook examples/basic.txt
```

## Performance

`python bench/benchmark.py` runs 1,000,000 operations (55% limit, 30% cancel, 15% market)
with about 1,700 resting orders on average. On my laptop (i5-11400H, CPython 3.12, WSL2):

- about **330,000 ops/s**
- median latency 2.3 µs, p99 17.8 µs
- 11.6× faster than the reference on the same 20,000 operations

Full numbers are in [bench/RESULTS.md](bench/RESULTS.md). They vary between runs on this
machine, so read them as an order of magnitude.

My first benchmark used uniform random prices. About half the limits crossed, the book
stayed almost empty, and the reference was as fast as the engine. Orders are
now placed around a drifting mid, so the book holds about 1,700 orders.

## Limitations

- One instrument, one thread, in memory.
- No order amend, IOC/FOK, stop orders, auctions or self-trade prevention.
- Lazy deletion trades memory for speed: in bad patterns, stale heap entries and dead orders
  can pile up.
- CPython means microseconds per operation. A C++ engine would use preallocated pools,
  intrusive linked lists and array-indexed price levels (see DESIGN.md).

## License

MIT
