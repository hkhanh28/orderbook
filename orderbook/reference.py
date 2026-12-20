"""Slow reference implementation used as the oracle in test_differential.py.

One unsorted list per side; the opposite side is sorted by (price, seq)
before each match.
"""

from __future__ import annotations

from orderbook.engine import AddResult, Side, Trade
from orderbook.errors import DuplicateOrderIdError, InvalidOrderError


def _require_positive_int(name: str, value: object) -> None:
    if type(value) is not int or value <= 0:
        raise InvalidOrderError(f"{name} must be a positive int, got {value!r}")


class ReferenceBook:
    """Same public API as OrderBook, implemented with plain lists sorted before each match."""

    def __init__(self) -> None:
        # Each resting order is a list: [order_id, side, price, seq, remaining].
        self._bids: list[list] = []
        self._asks: list[list] = []
        self._seen_ids: set[int] = set()
        self._seq = 0

    def _validate(self, order_id: object, side: object, quantity: object) -> None:
        _require_positive_int("order_id", order_id)
        if not isinstance(side, Side):
            raise InvalidOrderError(f"side must be a Side, got {side!r}")
        _require_positive_int("quantity", quantity)

    def _register(self, order_id: int) -> None:
        """Reject a reused id, otherwise mark it as used (it stays used forever)."""
        if order_id in self._seen_ids:
            raise DuplicateOrderIdError(f"order_id {order_id} was already used")
        self._seen_ids.add(order_id)

    def _match(
        self, order_id: int, side: Side, quantity: int, limit: int | None
    ) -> tuple[list[Trade], int]:
        if side is Side.BUY:
            book = self._asks
            book.sort(key=lambda o: (o[2], o[3]))  # lowest price, then earliest
        else:
            book = self._bids
            book.sort(key=lambda o: (-o[2], o[3]))  # highest price, then earliest
        trades: list[Trade] = []
        left = quantity
        while left > 0 and book:
            maker = book[0]
            price = maker[2]
            if limit is not None and (price > limit if side is Side.BUY else price < limit):
                break
            qty = min(left, maker[4])
            trades.append(Trade(order_id, maker[0], price, qty, side))
            left -= qty
            maker[4] -= qty
            if maker[4] == 0:
                book.pop(0)
        return trades, quantity - left

    def add_limit(self, order_id: int, side: Side, price: int, quantity: int) -> AddResult:
        """Match a limit order, then rest any remainder at ``price``."""
        self._validate(order_id, side, quantity)
        _require_positive_int("price", price)
        self._register(order_id)
        trades, filled = self._match(order_id, side, quantity, price)
        rest = quantity - filled
        if rest > 0:
            self._seq += 1
            own = self._bids if side is Side.BUY else self._asks
            own.append([order_id, side, price, self._seq, rest])
        return AddResult(order_id, trades, filled, rest, 0)

    def add_market(self, order_id: int, side: Side, quantity: int) -> AddResult:
        """Match a market order; any remainder is discarded."""
        self._validate(order_id, side, quantity)
        self._register(order_id)
        trades, filled = self._match(order_id, side, quantity, None)
        return AddResult(order_id, trades, filled, 0, quantity - filled)

    def cancel(self, order_id: int) -> bool:
        """Remove a resting order. False if it is unknown, filled or already cancelled."""
        _require_positive_int("order_id", order_id)
        for book in (self._bids, self._asks):
            for i, order in enumerate(book):
                if order[0] == order_id:
                    del book[i]
                    return True
        return False

    def best_bid(self) -> int | None:
        return max((o[2] for o in self._bids), default=None)

    def best_ask(self) -> int | None:
        return min((o[2] for o in self._asks), default=None)

    def depth(self, levels: int = 5) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
        """(bids, asks) as [(price, total_qty)], best first."""

        def aggregate(book: list[list], descending: bool) -> list[tuple[int, int]]:
            totals: dict[int, int] = {}
            for o in book:
                totals[o[2]] = totals.get(o[2], 0) + o[4]
            ordered = sorted(totals.items(), reverse=descending)
            return ordered[: max(levels, 0)]

        return aggregate(self._bids, True), aggregate(self._asks, False)

    def __len__(self) -> int:
        return len(self._bids) + len(self._asks)
