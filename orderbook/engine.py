"""Limit order book matching engine (price-time priority, integer ticks).

Data structures (trade-offs in DESIGN.md):

* Each side is a ``_HalfBook``: ``dict[price, PriceLevel]`` for O(1) access to a
  level, plus a ``heapq`` of price keys to find the best level.
* A ``PriceLevel`` is a FIFO ``deque`` of orders plus ``total_qty``, the sum of
  the *active* orders' remaining quantities.
* ``OrderBook._index`` maps order_id -> Order, so cancel is an O(1) lookup.
"""

from __future__ import annotations

import heapq
from collections import deque
from dataclasses import dataclass
from enum import Enum

from orderbook.errors import DuplicateOrderIdError, InvalidOrderError


class Side(Enum):
    BUY = "BUY"
    SELL = "SELL"


@dataclass(frozen=True, slots=True)
class Trade:
    """One fill between an incoming taker and a resting maker, at the maker's price."""

    taker_id: int
    maker_id: int
    price: int
    quantity: int
    taker_side: Side


@dataclass(frozen=True, slots=True)
class AddResult:
    """Outcome of adding an order."""

    order_id: int
    trades: list[Trade]
    filled_qty: int
    resting_qty: int  # 0 for market orders
    discarded_qty: int  # 0 for limit orders


class Order:
    """A resting order. ``active`` becomes False when it is filled or cancelled."""

    __slots__ = ("order_id", "side", "price", "remaining", "seq", "active")

    def __init__(self, order_id: int, side: Side, price: int, remaining: int, seq: int) -> None:
        self.order_id = order_id
        self.side = side
        self.price = price
        self.remaining = remaining
        self.seq = seq
        self.active = True


class PriceLevel:
    """All resting orders at one price on one side, in arrival (FIFO) order.

    The deque may still hold cancelled orders (lazy deletion); ``total_qty``
    counts only active ones, so it is always the true quantity at this price.
    """

    __slots__ = ("price", "orders", "total_qty")

    def __init__(self, price: int) -> None:
        self.price = price
        self.orders: deque[Order] = deque()
        self.total_qty = 0


class _HalfBook:
    """One side of the book.

    ``heap`` stores ``sign * price`` (+1 for asks, -1 for bids) so heap[0] is
    always the best price. Keys of deleted levels stay in the heap and are
    popped lazily in ``best_level``; ``levels`` is authoritative.
    """

    __slots__ = ("levels", "heap", "sign")

    def __init__(self, sign: int) -> None:
        self.levels: dict[int, PriceLevel] = {}
        self.heap: list[int] = []
        self.sign = sign

    def best_level(self) -> PriceLevel | None:
        """Best live level, discarding stale heap keys on the way. Amortized O(1)."""
        heap = self.heap
        while heap:
            level = self.levels.get(heap[0] * self.sign)
            if level is not None and level.total_qty > 0:
                return level
            heapq.heappop(heap)  # stale: level was emptied and deleted
        return None

    def get_or_create_level(self, price: int) -> PriceLevel:
        level = self.levels.get(price)
        if level is None:
            level = PriceLevel(price)
            self.levels[price] = level
            heapq.heappush(self.heap, self.sign * price)  # O(log H), only for a new level
        return level

    def delete_level(self, price: int) -> None:
        """Remove an empty level from the dict; its heap key becomes stale."""
        del self.levels[price]


class OrderBook:
    """Limit order book for one instrument with price-time priority matching."""

    def __init__(self) -> None:
        self._bids = _HalfBook(sign=-1)
        self._asks = _HalfBook(sign=+1)
        self._index: dict[int, Order] = {}  # live resting orders only
        self._seen_ids: set[int] = set()  # ids are never reused, even after cancel/fill
        self._next_seq = 0

    def add_limit(self, order_id: int, side: Side, price: int, quantity: int) -> AddResult:
        """Match against the opposite side up to ``price``; rest any remainder at ``price``.

        Raises InvalidOrderError or DuplicateOrderIdError before touching any state.
        """
        self._validate_new(order_id, side, quantity)
        _require_positive_int("price", price)
        self._check_unused(order_id)
        self._seen_ids.add(order_id)
        trades, filled = self._match(order_id, side, quantity, price)
        resting = quantity - filled
        if resting > 0:
            self._rest(Order(order_id, side, price, resting, self._take_seq()))
        return AddResult(order_id, trades, filled, resting, 0)

    def add_market(self, order_id: int, side: Side, quantity: int) -> AddResult:
        """Match at any price until filled or the opposite side is empty.

        The unfilled remainder is discarded (never rests) and reported as discarded_qty.
        """
        self._validate_new(order_id, side, quantity)
        self._check_unused(order_id)
        self._seen_ids.add(order_id)  # consumed even if nothing fills
        trades, filled = self._match(order_id, side, quantity, None)
        return AddResult(order_id, trades, filled, 0, quantity - filled)

    def cancel(self, order_id: int) -> bool:
        """Remove a resting order in O(1).

        The order stays in its deque marked inactive and _fill_level drops it later.
        Returns False if the id is unknown, filled or already cancelled; raises
        InvalidOrderError on a malformed id.
        """
        _require_positive_int("order_id", order_id)
        order = self._index.pop(order_id, None)
        if order is None:
            return False
        order.active = False
        book = self._bids if order.side is Side.BUY else self._asks
        level = book.levels[order.price]
        level.total_qty -= order.remaining
        if level.total_qty == 0:
            book.delete_level(order.price)  # its heap key is now stale
        return True

    def best_bid(self) -> int | None:
        """Highest resting bid price, or None if there are no bids."""
        level = self._bids.best_level()
        return None if level is None else level.price

    def best_ask(self) -> int | None:
        """Lowest resting ask price, or None if there are no asks."""
        level = self._asks.best_level()
        return None if level is None else level.price

    def depth(self, levels: int = 5) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
        """(bids, asks) as [(price, total_qty)], best first, empty levels excluded.

        O(P log k); not on the matching path.
        """
        bid_prices = heapq.nlargest(levels, self._bids.levels)
        ask_prices = heapq.nsmallest(levels, self._asks.levels)
        bids = [(p, self._bids.levels[p].total_qty) for p in bid_prices]
        asks = [(p, self._asks.levels[p].total_qty) for p in ask_prices]
        return bids, asks

    def __len__(self) -> int:
        """Number of live resting orders."""
        return len(self._index)

    def _check_invariants(self) -> None:
        """Raise AssertionError if any book invariant is broken. O(N), for tests only."""
        bid, ask = self.best_bid(), self.best_ask()
        assert bid is None or ask is None or bid < ask, f"crossed book: {bid} >= {ask}"
        members: dict[tuple[Side, int], set[int]] = {}
        for side, book in ((Side.BUY, self._bids), (Side.SELL, self._asks)):
            heap_prices = {book.sign * key for key in book.heap}
            for price, level in book.levels.items():
                assert level.price == price
                assert price in heap_prices, f"live level {price} missing from heap"
                active = [o for o in level.orders if o.active]
                assert level.total_qty == sum(o.remaining for o in active), f"total at {price}"
                assert level.total_qty > 0, f"empty level {price} not deleted"
                seqs = [o.seq for o in level.orders]
                assert seqs == sorted(seqs), f"FIFO order broken at {price}"
                members[(side, price)] = {id(o) for o in level.orders}
                for o in active:
                    assert self._index.get(o.order_id) is o, f"active order {o.order_id} unindexed"
        for order_id, o in self._index.items():
            assert o.order_id == order_id and o.active and o.remaining > 0, f"order {order_id}"
            assert id(o) in members.get((o.side, o.price), ()), f"order {order_id} misplaced"
        assert self._index.keys() <= self._seen_ids

    def _validate_new(self, order_id: object, side: object, quantity: object) -> None:
        _require_positive_int("order_id", order_id)
        if not isinstance(side, Side):
            raise InvalidOrderError(f"side must be a Side, got {side!r}")
        _require_positive_int("quantity", quantity)

    def _check_unused(self, order_id: int) -> None:
        if order_id in self._seen_ids:
            raise DuplicateOrderIdError(f"order_id {order_id} was already used")

    def _take_seq(self) -> int:
        self._next_seq += 1
        return self._next_seq

    def _match(
        self, taker_id: int, taker_side: Side, quantity: int, limit_price: int | None
    ) -> tuple[list[Trade], int]:
        """Fill ``quantity`` against the opposite side. ``limit_price=None`` = market order.

        Returns (trades in execution order, filled quantity).
        """
        book = self._asks if taker_side is Side.BUY else self._bids
        trades: list[Trade] = []
        left = quantity
        while left > 0:
            level = book.best_level()
            if level is None or not _crosses(taker_side, level.price, limit_price):
                break
            left = self._fill_level(level, taker_id, taker_side, left, trades)
            if level.total_qty == 0:
                book.delete_level(level.price)
        return trades, quantity - left

    def _fill_level(
        self, level: PriceLevel, taker_id: int, taker_side: Side, left: int, trades: list[Trade]
    ) -> int:
        """Fill makers at one level in FIFO order. Returns the taker's unfilled quantity."""
        queue = level.orders
        while left > 0 and level.total_qty > 0:
            maker = queue[0]
            if not maker.active:  # lazily deleted (cancelled): drop it now
                queue.popleft()
                continue
            qty = min(left, maker.remaining)
            trades.append(Trade(taker_id, maker.order_id, level.price, qty, taker_side))
            maker.remaining -= qty
            level.total_qty -= qty
            left -= qty
            if maker.remaining == 0:  # fully filled: leaves the book
                maker.active = False
                queue.popleft()
                del self._index[maker.order_id]
        return left

    def _rest(self, order: Order) -> None:
        """Append to the back of its price level (creating the level if new)."""
        book = self._bids if order.side is Side.BUY else self._asks
        level = book.get_or_create_level(order.price)
        level.orders.append(order)
        level.total_qty += order.remaining
        self._index[order.order_id] = order


def _require_positive_int(name: str, value: object) -> None:
    # type() not isinstance(): bool is a subclass of int
    if type(value) is not int or value <= 0:
        raise InvalidOrderError(f"{name} must be a positive int, got {value!r}")


def _crosses(taker_side: Side, maker_price: int, limit_price: int | None) -> bool:
    """True if a taker with ``limit_price`` may trade at ``maker_price``."""
    if limit_price is None:  # market order: any price
        return True
    if taker_side is Side.BUY:
        return maker_price <= limit_price
    return maker_price >= limit_price
