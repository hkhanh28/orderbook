"""Unit tests for OrderBook.

Every scenario is written once from the point of view of the *taker side*
and parametrized over Side. For a SELL taker all prices are mirrored around
100 (p -> 200 - p), so "buy limit 105 against ask 100" becomes
"sell limit 95 against bid 100".
"""

from __future__ import annotations

import pytest

from orderbook.engine import AddResult, OrderBook, Side, Trade
from orderbook.errors import DuplicateOrderIdError, InvalidOrderError

SIDES = [Side.BUY, Side.SELL]
OPP = {Side.BUY: Side.SELL, Side.SELL: Side.BUY}


def px(taker: Side, p: int) -> int:
    """Price p as seen by a BUY taker, mirrored for a SELL taker."""
    return p if taker is Side.BUY else 200 - p


def side_depth(book: OrderBook, side: Side, levels: int = 10) -> list[tuple[int, int]]:
    bids, asks = book.depth(levels)
    return bids if side is Side.BUY else asks


def best(book: OrderBook, side: Side) -> int | None:
    return book.best_bid() if side is Side.BUY else book.best_ask()


@pytest.fixture
def book() -> OrderBook:
    return OrderBook()


@pytest.mark.parametrize("side", SIDES)
def test_limit_rests_on_empty_book(book: OrderBook, side: Side) -> None:
    res = book.add_limit(1, side, 100, 10)
    assert res == AddResult(1, [], 0, 10, 0)
    assert best(book, side) == 100
    assert best(book, OPP[side]) is None
    assert side_depth(book, side) == [(100, 10)]
    assert side_depth(book, OPP[side]) == []
    assert len(book) == 1
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_exact_full_fill_both_leave_book(book: OrderBook, taker: Side) -> None:
    book.add_limit(1, OPP[taker], px(taker, 100), 5)
    res = book.add_limit(2, taker, px(taker, 100), 5)
    assert res == AddResult(2, [Trade(2, 1, px(taker, 100), 5, taker)], 5, 0, 0)
    assert len(book) == 0
    assert book.depth() == ([], [])
    assert book.best_bid() is None and book.best_ask() is None
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_taker_partially_fills_maker_maker_keeps_priority(
    book: OrderBook, taker: Side
) -> None:
    maker_side = OPP[taker]
    book.add_limit(1, maker_side, px(taker, 100), 10)
    book.add_limit(2, maker_side, px(taker, 100), 5)
    res = book.add_limit(3, taker, px(taker, 100), 4)
    assert res.trades == [Trade(3, 1, px(taker, 100), 4, taker)]
    assert side_depth(book, maker_side) == [(px(taker, 100), 11)]
    # Maker 1 still has priority with its reduced quantity (6).
    res = book.add_limit(4, taker, px(taker, 100), 7)
    assert res.trades == [
        Trade(4, 1, px(taker, 100), 6, taker),
        Trade(4, 2, px(taker, 100), 1, taker),
    ]
    assert side_depth(book, maker_side) == [(px(taker, 100), 4)]
    assert len(book) == 1
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_maker_partially_fills_taker_remainder_rests(book: OrderBook, taker: Side) -> None:
    book.add_limit(1, OPP[taker], px(taker, 100), 4)
    res = book.add_limit(2, taker, px(taker, 101), 10)
    assert res == AddResult(2, [Trade(2, 1, px(taker, 100), 4, taker)], 4, 6, 0)
    assert side_depth(book, taker) == [(px(taker, 101), 6)]
    assert side_depth(book, OPP[taker]) == []
    assert best(book, taker) == px(taker, 101)
    assert len(book) == 1
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_sweep_three_price_levels(book: OrderBook, taker: Side) -> None:
    maker_side = OPP[taker]
    # Inserted out of price order on purpose.
    book.add_limit(1, maker_side, px(taker, 102), 2)
    book.add_limit(2, maker_side, px(taker, 100), 2)
    book.add_limit(3, maker_side, px(taker, 101), 2)
    book.add_limit(4, maker_side, px(taker, 104), 2)  # beyond the limit: must not trade
    res = book.add_limit(5, taker, px(taker, 103), 7)
    assert res.trades == [
        Trade(5, 2, px(taker, 100), 2, taker),
        Trade(5, 3, px(taker, 101), 2, taker),
        Trade(5, 1, px(taker, 102), 2, taker),
    ]
    assert (res.filled_qty, res.resting_qty, res.discarded_qty) == (6, 1, 0)
    assert side_depth(book, maker_side) == [(px(taker, 104), 2)]
    assert side_depth(book, taker) == [(px(taker, 103), 1)]
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_fifo_earlier_maker_fills_first(book: OrderBook, taker: Side) -> None:
    book.add_limit(1, OPP[taker], px(taker, 100), 5)
    book.add_limit(2, OPP[taker], px(taker, 100), 5)
    res = book.add_limit(3, taker, px(taker, 100), 5)
    assert res.trades == [Trade(3, 1, px(taker, 100), 5, taker)]
    assert side_depth(book, OPP[taker]) == [(px(taker, 100), 5)]
    assert len(book) == 1
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_trade_price_is_maker_price(book: OrderBook, taker: Side) -> None:
    book.add_limit(1, OPP[taker], px(taker, 100), 3)
    res = book.add_limit(2, taker, px(taker, 105), 3)
    assert res.trades == [Trade(2, 1, px(taker, 100), 3, taker)]
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_non_crossing_limit_does_not_trade(book: OrderBook, taker: Side) -> None:
    book.add_limit(1, OPP[taker], px(taker, 101), 3)
    res = book.add_limit(2, taker, px(taker, 100), 3)
    assert res == AddResult(2, [], 0, 3, 0)
    assert best(book, taker) == px(taker, 100)
    assert best(book, OPP[taker]) == px(taker, 101)
    assert len(book) == 2
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_market_into_empty_side_discards_all(book: OrderBook, taker: Side) -> None:
    book.add_limit(1, taker, px(taker, 99), 3)  # same side as taker: not matchable
    res = book.add_market(2, taker, 5)
    assert res == AddResult(2, [], 0, 0, 5)
    assert len(book) == 1
    assert side_depth(book, taker) == [(px(taker, 99), 3)]
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_market_larger_than_book_sweeps_and_discards(book: OrderBook, taker: Side) -> None:
    book.add_limit(1, OPP[taker], px(taker, 100), 2)
    book.add_limit(2, OPP[taker], px(taker, 101), 3)
    res = book.add_market(3, taker, 10)
    assert res == AddResult(
        3,
        [Trade(3, 1, px(taker, 100), 2, taker), Trade(3, 2, px(taker, 101), 3, taker)],
        5,
        0,
        5,
    )
    assert len(book) == 0
    assert book.depth() == ([], [])  # the remainder never rests
    assert book.cancel(3) is False
    book._check_invariants()


@pytest.mark.parametrize("side", SIDES)
def test_cancel_resting_order_removed(book: OrderBook, side: Side) -> None:
    book.add_limit(1, side, 100, 5)
    book.add_limit(2, side, 100, 7)
    assert book.cancel(1) is True
    assert side_depth(book, side) == [(100, 7)]
    assert len(book) == 1
    assert book.cancel(2) is True
    assert side_depth(book, side) == []
    assert best(book, side) is None
    assert len(book) == 0
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_cancelled_order_never_trades(book: OrderBook, taker: Side) -> None:
    book.add_limit(1, OPP[taker], px(taker, 100), 5)
    book.add_limit(2, OPP[taker], px(taker, 101), 5)
    assert book.cancel(1) is True
    res = book.add_limit(3, taker, px(taker, 101), 8)
    assert res.trades == [Trade(3, 2, px(taker, 101), 5, taker)]
    assert all(t.maker_id != 1 for t in res.trades)
    assert side_depth(book, taker) == [(px(taker, 101), 3)]
    book._check_invariants()


def test_cancel_unknown_id_returns_false(book: OrderBook) -> None:
    assert book.cancel(999) is False
    book.add_limit(1, Side.BUY, 100, 5)
    assert book.cancel(2) is False
    assert len(book) == 1
    book._check_invariants()


@pytest.mark.parametrize("side", SIDES)
def test_cancel_twice_second_returns_false(book: OrderBook, side: Side) -> None:
    book.add_limit(1, side, 100, 5)
    assert book.cancel(1) is True
    assert book.cancel(1) is False
    assert len(book) == 0
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_cancel_after_full_fill_returns_false(book: OrderBook, taker: Side) -> None:
    book.add_limit(1, OPP[taker], px(taker, 100), 5)
    book.add_limit(2, taker, px(taker, 100), 5)
    assert book.cancel(1) is False  # maker fully filled
    assert book.cancel(2) is False  # taker fully filled, never rested
    assert len(book) == 0
    book._check_invariants()


@pytest.mark.parametrize("taker", SIDES)
def test_cancel_middle_of_queue_preserves_fifo(book: OrderBook, taker: Side) -> None:
    for oid, qty in ((1, 1), (2, 2), (3, 3)):
        book.add_limit(oid, OPP[taker], px(taker, 100), qty)
    assert book.cancel(2) is True
    assert side_depth(book, OPP[taker]) == [(px(taker, 100), 4)]
    res = book.add_limit(4, taker, px(taker, 100), 4)
    assert res.trades == [
        Trade(4, 1, px(taker, 100), 1, taker),
        Trade(4, 3, px(taker, 100), 3, taker),
    ]
    assert len(book) == 0
    book._check_invariants()


@pytest.mark.parametrize("side", SIDES)
def test_level_removed_by_cancel_then_price_reused(book: OrderBook, side: Side) -> None:
    book.add_limit(1, side, 100, 5)
    book.add_limit(2, side, 99 if side is Side.BUY else 101, 5)
    assert book.cancel(1) is True
    assert [p for p, _ in side_depth(book, side)] == [99 if side is Side.BUY else 101]
    book.add_limit(3, side, 100, 4)  # same price, new level (old heap key is stale)
    assert side_depth(book, side)[0] == (100, 4)
    assert best(book, side) == 100
    assert len(book) == 2
    book._check_invariants()


def _snapshot(book: OrderBook) -> tuple:
    return book.depth(10), len(book), book.best_bid(), book.best_ask()


@pytest.mark.parametrize("taker", SIDES)
def test_duplicate_id_raises_book_unchanged(book: OrderBook, taker: Side) -> None:
    book.add_limit(1, OPP[taker], px(taker, 100), 5)
    book.add_limit(2, taker, px(taker, 100), 5)  # fills 1; 1 and 2 are now dead ids
    book.add_limit(3, OPP[taker], px(taker, 101), 4)  # live resting order
    book.add_limit(4, taker, px(taker, 98), 4)
    book.add_market(5, taker, 1)  # market ids are consumed too
    before = _snapshot(book)
    for dup in (1, 2, 3, 5):
        with pytest.raises(DuplicateOrderIdError):
            book.add_limit(dup, taker, px(taker, 105), 10)
        with pytest.raises(DuplicateOrderIdError):
            book.add_market(dup, taker, 10)
        assert _snapshot(book) == before
    book.cancel(3)
    with pytest.raises(DuplicateOrderIdError):  # cancelled ids stay consumed
        book.add_limit(3, OPP[taker], px(taker, 101), 4)
    book._check_invariants()


BAD_INTS = [0, -1, 1.5, 100.0, True, False, "1", None]


@pytest.mark.parametrize("bad", BAD_INTS)
def test_invalid_inputs_raise_book_unchanged(book: OrderBook, bad: object) -> None:
    book.add_limit(1, Side.BUY, 99, 5)
    book.add_limit(2, Side.SELL, 101, 5)
    before = _snapshot(book)
    calls = [
        lambda: book.add_limit(bad, Side.BUY, 101, 1),  # id
        lambda: book.add_limit(10, Side.BUY, bad, 1),  # price
        lambda: book.add_limit(11, Side.BUY, 101, bad),  # quantity
        lambda: book.add_limit(12, "BUY", 101, 1),  # side
        lambda: book.add_market(bad, Side.BUY, 1),
        lambda: book.add_market(13, Side.BUY, bad),
        lambda: book.add_market(14, None, 1),
        lambda: book.cancel(bad),  # malformed id raises, unknown id returns False
    ]
    for call in calls:
        with pytest.raises(InvalidOrderError):
            call()
        assert _snapshot(book) == before
    # An invalid order is reported before a duplicate id; a rejected op does not consume its id.
    with pytest.raises(InvalidOrderError):
        book.add_limit(1, Side.BUY, bad, 1)
    assert book.add_limit(10, Side.BUY, 101, 1).filled_qty == 1
    book._check_invariants()


@pytest.mark.parametrize("side", SIDES)
def test_best_price_after_stale_heap_entries(book: OrderBook, side: Side) -> None:
    # Written for asks, mirrored for bids.
    mirror = (lambda p: p) if side is Side.SELL else (lambda p: 200 - p)
    # Best levels in order: 100 (best), 101, 102 for asks; mirrored for bids.
    book.add_limit(1, side, mirror(100), 1)
    book.add_limit(2, side, mirror(101), 1)
    book.add_limit(3, side, mirror(102), 1)
    book.add_limit(4, side, mirror(100), 1)
    assert book.cancel(1) is True
    assert best(book, side) == mirror(100)  # level still has order 4
    assert book.cancel(4) is True
    assert best(book, side) == mirror(101)  # stale key for 100 skipped
    assert book.cancel(2) is True
    assert best(book, side) == mirror(102)
    book.add_limit(5, side, mirror(100), 2)  # recreate 100: price now twice in heap
    assert best(book, side) == mirror(100)
    assert book.cancel(5) is True
    assert book.cancel(3) is True
    assert best(book, side) is None
    assert book.depth() == ([], [])
    book._check_invariants()


# Symmetry check: replay scenarios with a BUY and a SELL taker; normalized results must match.
#
# A scenario is a list of ops written for a BUY taker: ("L", id, role, price, qty)
# limit, ("K", id, role, qty) market, ("C", id) cancel. Role "T" is the taker
# side, "M" the maker side. replay() runs it with the given taker side (mirroring
# prices for SELL) and maps every output back into the BUY frame, so the two
# runs must produce identical normalized output.

SCENARIOS: dict[str, list[tuple]] = {
    "exact_fill": [("L", 1, "M", 100, 5), ("L", 2, "T", 100, 5)],
    "taker_partial": [
        ("L", 1, "M", 100, 10),
        ("L", 2, "M", 100, 5),
        ("L", 3, "T", 100, 4),
        ("L", 4, "T", 100, 7),
    ],
    "maker_partial": [("L", 1, "M", 100, 4), ("L", 2, "T", 101, 10)],
    "sweep": [
        ("L", 1, "M", 102, 2),
        ("L", 2, "M", 100, 2),
        ("L", 3, "M", 101, 2),
        ("L", 4, "M", 104, 2),
        ("L", 5, "T", 103, 7),
    ],
    "fifo": [("L", 1, "M", 100, 5), ("L", 2, "M", 100, 5), ("L", 3, "T", 100, 5)],
    "maker_price": [("L", 1, "M", 100, 3), ("L", 2, "T", 105, 3)],
    "market_empty": [("L", 1, "T", 99, 3), ("K", 2, "T", 5)],
    "market_too_big": [
        ("L", 1, "M", 100, 2),
        ("L", 2, "M", 101, 3),
        ("L", 3, "T", 99, 4),
        ("K", 4, "T", 10),
    ],
    "cancel_middle": [
        ("L", 1, "M", 100, 1),
        ("L", 2, "M", 100, 2),
        ("L", 3, "M", 100, 3),
        ("C", 2),
        ("L", 4, "T", 100, 4),
    ],
}


def replay(ops: list[tuple], taker: Side) -> list:
    book = OrderBook()
    role = {"T": taker, "M": OPP[taker]}
    rel = {taker: "T", OPP[taker]: "M"}
    out: list = []
    for op in ops:
        kind = op[0]
        if kind == "L":
            _, oid, r, price, qty = op
            res = book.add_limit(oid, role[r], px(taker, price), qty)
        elif kind == "K":  # market
            _, oid, r, qty = op
            res = book.add_market(oid, role[r], qty)
        else:
            out.append(("C", book.cancel(op[1])))
            continue
        trades = [(t.taker_id, t.maker_id, px(taker, t.price), t.quantity, rel[t.taker_side])
                  for t in res.trades]
        out.append((res.order_id, trades, res.filled_qty, res.resting_qty, res.discarded_qty))
        book._check_invariants()
    taker_levels = [(px(taker, p), q) for p, q in side_depth(book, taker)]
    maker_levels = [(px(taker, p), q) for p, q in side_depth(book, OPP[taker])]
    out.append(("depth", taker_levels, maker_levels, len(book)))
    return out


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_symmetric_sell_side(scenario: str) -> None:
    buy_run = replay(SCENARIOS[scenario], Side.BUY)
    sell_run = replay(SCENARIOS[scenario], Side.SELL)
    assert buy_run == sell_run


def test_invariant_checker_detects_corruption(book: OrderBook) -> None:
    """Guard against a checker that silently passes everything."""
    book.add_limit(1, Side.BUY, 99, 5)
    book.add_limit(2, Side.SELL, 101, 5)
    book._check_invariants()
    book._bids.levels[99].total_qty = 4  # total no longer matches the orders
    with pytest.raises(AssertionError):
        book._check_invariants()
    book._bids.levels[99].total_qty = 5
    book._index[2].remaining = 0  # indexed order with nothing left
    with pytest.raises(AssertionError):
        book._check_invariants()
    book._index[2].remaining = 5
    book._asks.heap.clear()  # live level with no heap key: best_ask would be wrong
    with pytest.raises(AssertionError):
        book._check_invariants()
