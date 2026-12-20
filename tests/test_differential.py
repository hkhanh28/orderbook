"""Randomized differential test: OrderBook vs ReferenceBook.

The same random operation stream goes to the engine and to the slow reference
implementation (plain lists, linear scans). After every operation both must
return the same value (or raise the same error type) and agree on depth(10),
best bid/ask and len, and the engine's invariants must hold.
"""

from __future__ import annotations

import random

import pytest

from orderbook.engine import OrderBook, Side
from orderbook.reference import ReferenceBook

SEEDS = range(200)
OPS_PER_SEED = 2_000
MID = 100
BAND = 5  # prices in [95, 105]: narrow, so crossing is frequent

Op = tuple  # ("limit", id, side, price, qty) | ("market", id, side, qty) | ("cancel", id)


class OpGenerator:
    """Random op mix: 2% invalid, 55% limit, 30% cancel, 13% market."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.next_id = 1
        self.issued: list[int] = []

    def new_id(self) -> int:
        oid = self.next_id
        self.next_id += 1
        self.issued.append(oid)
        return oid

    def side(self) -> Side:
        return self.rng.choice((Side.BUY, Side.SELL))

    def next_op(self, live_ids: list[int]) -> Op:
        r = self.rng.random()
        if r < 0.02:
            return self.invalid_op()
        if r < 0.57:
            price = self.rng.randint(MID - BAND, MID + BAND)
            return ("limit", self.new_id(), self.side(), price, self.rng.randint(1, 10))
        if r < 0.87:
            return ("cancel", self.cancel_target(live_ids))
        return ("market", self.new_id(), self.side(), self.rng.randint(1, 15))

    def cancel_target(self, live_ids: list[int]) -> int:
        r = self.rng.random()
        if live_ids and r < 0.8:
            return self.rng.choice(live_ids)  # live resting order
        if self.issued and r < 0.95:
            return self.rng.choice(self.issued)  # may be filled, cancelled or still live
        return self.next_id + 1_000  # never issued

    def invalid_op(self) -> Op:
        rng = self.rng
        dup = rng.choice(self.issued) if self.issued else 1
        fresh = self.next_id  # not consumed: a rejected op must not use up its id
        return rng.choice(
            [
                ("limit", fresh, self.side(), 0, 5),
                ("limit", fresh, self.side(), -3, 5),
                ("limit", fresh, self.side(), 100.5, 5),
                ("limit", fresh, self.side(), 100, 0),
                ("limit", fresh, self.side(), 100, True),
                ("limit", True, self.side(), 100, 5),
                ("limit", fresh, "BUY", 100, 5),
                ("limit", dup, self.side(), 100, 5),
                ("limit", dup, self.side(), 0, 5),  # invalid AND duplicate
                ("market", fresh, self.side(), -1),
                ("market", dup, self.side(), 5),
                ("market", -fresh, self.side(), 5),
                ("cancel", 0),
                ("cancel", -7),
                ("cancel", 3.0),
                ("cancel", None),
            ]
        )


def apply(book: OrderBook | ReferenceBook, op: Op) -> tuple:
    """Run one op; return ("ok", result) or ("err", exception type)."""
    kind, *args = op
    try:
        if kind == "limit":
            return ("ok", book.add_limit(*args))
        if kind == "market":
            return ("ok", book.add_market(*args))
        return ("ok", book.cancel(*args))
    except ValueError as exc:  # both error types subclass ValueError
        return ("err", type(exc))


def observe(book: OrderBook | ReferenceBook) -> tuple:
    return book.depth(10), book.best_bid(), book.best_ask(), len(book)


@pytest.mark.parametrize("seed", SEEDS)
def test_engine_matches_reference(seed: int) -> None:
    rng = random.Random(seed)
    gen = OpGenerator(rng)
    engine = OrderBook()
    ref = ReferenceBook()
    for step in range(OPS_PER_SEED):
        op = gen.next_op(list(engine._index))
        got, want = apply(engine, op), apply(ref, op)
        context = f"seed={seed} step={step} op={op!r}"
        assert got == want, context
        assert observe(engine) == observe(ref), context
        engine._check_invariants()
