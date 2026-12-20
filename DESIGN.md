# Design notes

Why the engine is built the way it is. Code references are to `orderbook/engine.py`
unless stated otherwise.

P is the number of price levels on one side. H is the size of that side's heap, which can
be larger than P because it also holds stale keys (section 3).

## 1. Finding the best price

Each side (`_HalfBook`) has a `dict[price, PriceLevel]` that holds the levels, plus a
`heapq` of prices used only to find the best one. The heap can hold stale prices; the dict
is what counts.

| Option | New level | Remove level | Best price | Ordered walk (depth) | Stdlib |
|---|---|---|---|---|---|
| heap + dict | O(log H) push | O(1), key goes stale | amortized O(1) | O(P log k) | yes |
| sorted list + `bisect` | O(P) insert | O(P) | O(1) | O(k) | yes |
| balanced tree / skip list | O(log P) | O(log P) | O(log P) | O(k) | no |

`bisect` on a sorted list would probably be fine in practice: `list.insert` is a C memmove
and P is small. In principle, though, adding or removing a level costs O(P). It would be
the better choice if `depth()` were called on every operation, since it gives the ordered
walk for free.

A balanced tree is O(log P) for everything, but it isn't in the standard library and this
project has no runtime dependencies.

The heap gives the best price cheaply, which is the only ordered query matching needs. Its
weakness is that you can't delete an arbitrary element cheaply. Lazy deletion handles that.

`heapq` is a min-heap, so bids store `-price`. Each `_HalfBook` keeps `sign` (+1 for asks,
-1 for bids) and pushes `sign * price`, which lets the same `best_level` code serve both
sides.

## 2. Integer prices

Prices are `int` ticks everywhere. `_require_positive_int` checks `type(x) is int`, which
rejects floats and also `bool` (`True` is an `int` subclass and would otherwise pass as 1).

- Most decimal prices aren't exact in binary floating point (`0.1 + 0.2 != 0.3`). Matching
  compares `ask <= bid`, and that comparison has to be exact, or two prices that look equal
  end up in different levels.
- Exchanges quote in ticks (price = ticks × tick size), so converting at the edge keeps the
  core exact.
- `decimal.Decimal` would also be exact, but it is slower and not needed once prices are
  ticks.

## 3. Lazy deletion

Used in two places.

Cancel inside a level (`OrderBook.cancel`): the order is found through `_index` in O(1),
marked `active = False`, its quantity is subtracted from `level.total_qty`, and it is
removed from `_index`. It stays in the level's deque, because finding it there would be an
O(n) scan. `_fill_level` pops inactive orders when they reach the front. If the cancel
empties the level, the whole level is deleted, dead orders included.

Empty levels in the heap (`_HalfBook.delete_level`): the level is removed from the dict but
its price stays in the heap, because removing an arbitrary heap element is O(H).
`best_level` pops prices from the top until it finds one whose level exists and has
quantity.

Why this stays correct:

- `total_qty` is always updated straight away, so `depth()` and the "is this level empty?"
  check are exact. Only the physical removal waits.
- `cancel` sets `active = False` before anything else, and `_fill_level` checks it before
  filling, so a cancelled order can't trade.
- A heap key is only trusted if `levels.get(price)` returns a live level.

The same price can be in the heap twice. If level 100 is deleted and an order later arrives
at 100, `get_or_create_level` creates a new level and pushes 100 again. Both keys look up
`levels[100]`, so they always see the current level: if it is alive both report 100, if
not both get popped. A key isn't tied to a particular level object, so it can't point at a
dead one.

Worst cases:

- Heap: there is one key per level creation, and a key is only popped when it reaches the
  top. Levels created and deleted behind the best price leave buried stale keys, so H can
  be much larger than P and push/pop cost O(log H). Each key is popped once, and that pop
  can be charged to the push that created it, so best price stays amortized O(1).
- Deque: a cancelled order stays until it reaches the front or its level is deleted. A
  large order at the front that never trades, with many orders added and cancelled behind
  it, keeps many dead orders around. One match can then pop k dead orders at once, an O(k)
  latency spike, though still amortized O(1) per cancel.

Both could be bounded with periodic compaction (rebuild the heap when it is more than twice
P, rebuild a deque when dead orders outnumber live ones). The benchmark didn't need it.

The eager alternative is `deque.remove(order)` plus removing the heap key and re-heapifying
on cancel. It is easier to reason about but O(n) per cancel, and cancels are 30% of the
benchmark traffic.

## 4. A deque per price level

Price-time priority needs append at the back (a new resting order) and pop from the front
(the oldest order fills first). Both are O(1) on a `deque`; `list.pop(0)` is O(n).

A dict keyed by order id, relying on insertion order, would also work and would allow an
eager O(1) cancel with `del`. I kept the deque because it is the natural FIFO structure and
lazy deletion already makes cancel O(1).

## 5. Sequence numbers instead of timestamps

Each resting order gets an increasing integer `seq` from `OrderBook._take_seq()`.

- The same input always gives the same output, which is what makes the differential and
  golden-file tests possible.
- Sequence numbers never tie; two timestamps can.
- A counter can't go backwards, a wall clock can.

The deque order already is time priority. `seq` is kept so `_check_invariants` can verify
FIFO order within each level.

## 6. Smaller decisions

- Validate before mutating (`_validate_new`, `_check_unused`, then change state). A raised
  error leaves the book unchanged, and a rejected order doesn't use up its id.
- `cancel` with a malformed id raises `InvalidOrderError`; a well-formed id that is unknown
  or dead returns `False`.
- Market order ids are used up even when nothing fills. Ids are unique for the book's
  lifetime.
- `depth()` runs `nlargest`/`nsmallest` over the dict keys, not the heap, because the heap
  holds stale keys and isn't sorted.
- `ReferenceBook` shares no matching or validation code with the engine, only the result
  types. A bug copied into both would be invisible to the differential test.

## 7. Future work

- Amend: a quantity decrease at the same price keeps priority (reduce `remaining` and
  `total_qty` in place). A price change or quantity increase loses it (cancel and re-add
  with a new `seq`).
- IOC: run `_match` with a limit price, then discard the remainder instead of resting it.
  FOK: first walk the opposite levels summing `total_qty` while the price crosses, without
  changing anything, and reject if there isn't enough.
- Self-trade prevention: add an account id to `Order` and check it in `_fill_level`.
- Bounded memory: keep a set of prices currently in the heap so it never holds duplicates,
  and compact a deque when dead orders outnumber live ones.
- Multiple instruments: a `dict[symbol, OrderBook]`. Books are independent, so they could
  run on separate threads or processes.

A C++ version would avoid most of the overhead here: orders would come from a preallocated
pool, each price level would be an intrusive doubly linked list (so cancel unlinks directly
and lazy deletion isn't needed), and levels would live in an array indexed by
`price - base` instead of a dict and a heap. I haven't built that, so I can't give numbers.
