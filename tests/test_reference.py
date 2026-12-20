"""Sanity tests for ReferenceBook, the simple implementation the engine is checked against."""

from __future__ import annotations

import pytest

from orderbook.engine import AddResult, Side, Trade
from orderbook.errors import DuplicateOrderIdError, InvalidOrderError
from orderbook.reference import ReferenceBook


def test_rest_on_empty_book() -> None:
    book = ReferenceBook()
    res = book.add_limit(1, Side.BUY, 100, 10)
    assert res == AddResult(1, [], 0, 10, 0)
    assert book.best_bid() == 100
    assert book.best_ask() is None
    assert book.depth() == ([(100, 10)], [])
    assert len(book) == 1


def test_simple_cross_at_maker_price() -> None:
    book = ReferenceBook()
    book.add_limit(1, Side.SELL, 100, 5)
    res = book.add_limit(2, Side.BUY, 105, 5)
    assert res.trades == [Trade(2, 1, 100, 5, Side.BUY)]
    assert res.filled_qty == 5 and res.resting_qty == 0
    assert len(book) == 0


def test_fifo_at_same_price() -> None:
    book = ReferenceBook()
    book.add_limit(1, Side.SELL, 100, 3)
    book.add_limit(2, Side.SELL, 100, 3)
    res = book.add_limit(3, Side.BUY, 100, 4)
    assert res.trades == [Trade(3, 1, 100, 3, Side.BUY), Trade(3, 2, 100, 1, Side.BUY)]
    assert book.depth() == ([], [(100, 2)])


def test_market_discard() -> None:
    book = ReferenceBook()
    book.add_limit(1, Side.BUY, 99, 4)
    res = book.add_market(2, Side.SELL, 10)
    assert res == AddResult(2, [Trade(2, 1, 99, 4, Side.SELL)], 4, 0, 6)
    assert len(book) == 0


def test_cancel_true_then_false() -> None:
    book = ReferenceBook()
    book.add_limit(1, Side.BUY, 99, 4)
    assert book.cancel(1) is True
    assert book.cancel(1) is False
    assert book.cancel(42) is False
    assert len(book) == 0
    with pytest.raises(InvalidOrderError):
        book.cancel(0)


def test_duplicate_id_raises() -> None:
    book = ReferenceBook()
    book.add_limit(1, Side.BUY, 99, 4)
    book.cancel(1)
    with pytest.raises(DuplicateOrderIdError):
        book.add_limit(1, Side.BUY, 99, 4)
    with pytest.raises(InvalidOrderError):
        book.add_limit(2, Side.BUY, 99, True)
