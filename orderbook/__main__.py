"""Command-line demo: ``python -m orderbook <file>``.

Reads one command per line (LIMIT, MARKET, CANCEL, PRINT) and prints the results.
A bad line prints ``ERROR line=<n> <message>`` and processing continues.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from typing import TextIO

from orderbook.engine import AddResult, OrderBook, Side

USAGE = {
    "LIMIT": "LIMIT <id> <BUY|SELL> <price> <qty>",
    "MARKET": "MARKET <id> <BUY|SELL> <qty> (a market order takes no price)",
    "CANCEL": "CANCEL <id>",
    "PRINT": "PRINT",
}
ARITY = {"LIMIT": 4, "MARKET": 3, "CANCEL": 1, "PRINT": 0}
_INT = re.compile(r"[+-]?[0-9]+")


class CommandError(ValueError):
    """A line that cannot be parsed."""


def _int(field: str, token: str) -> int:
    # Only plain decimal integers: "1.5", "1e3" and "abc" are rejected here.
    if not _INT.fullmatch(token):
        raise CommandError(f"{field}: expected an integer, got {token!r}")
    return int(token)


def _side(token: str) -> Side:
    if token not in ("BUY", "SELL"):
        raise CommandError(f"side must be BUY or SELL, got {token!r}")
    return Side(token)


def _print_add(result: AddResult, out: TextIO) -> None:
    for t in result.trades:
        out.write(
            f"TRADE taker={t.taker_id} maker={t.maker_id} side={t.taker_side.value} "
            f"price={t.price} qty={t.quantity}\n"
        )
    if result.resting_qty > 0:
        out.write(f"RESTING id={result.order_id} qty={result.resting_qty}\n")
    if result.discarded_qty > 0:
        out.write(f"DISCARDED id={result.order_id} qty={result.discarded_qty}\n")


def _print_book(book: OrderBook, out: TextIO) -> None:
    # There are never more levels than resting orders, so this is the whole book.
    bids, asks = book.depth(len(book))
    out.write("--- BOOK ---\n")
    for price, qty in reversed(asks):  # high -> low, so the best ask is printed last
        out.write(f"ASK {price} {qty}\n")
    for price, qty in bids:  # best (highest) bid first
        out.write(f"BID {price} {qty}\n")
    out.write("------------\n")


def _execute(book: OrderBook, tokens: list[str], out: TextIO) -> None:
    cmd, args = tokens[0], tokens[1:]
    if cmd not in ARITY:
        raise CommandError(f"unknown command {cmd!r}")
    if len(args) != ARITY[cmd]:
        raise CommandError(f"usage: {USAGE[cmd]}")
    if cmd == "LIMIT":
        order_id, side = _int("order_id", args[0]), _side(args[1])
        price, qty = _int("price", args[2]), _int("qty", args[3])
        _print_add(book.add_limit(order_id, side, price, qty), out)
    elif cmd == "MARKET":
        order_id, side, qty = _int("order_id", args[0]), _side(args[1]), _int("qty", args[2])
        _print_add(book.add_market(order_id, side, qty), out)
    elif cmd == "CANCEL":
        order_id = _int("order_id", args[0])
        status = "CANCELLED" if book.cancel(order_id) else "CANCEL_REJECTED"
        out.write(f"{status} id={order_id}\n")
    else:
        _print_book(book, out)


def run(lines: Iterable[str], out: TextIO) -> None:
    """Execute every command in ``lines`` on a fresh book, writing results to ``out``."""
    book = OrderBook()
    for line_no, line in enumerate(lines, start=1):
        tokens = line.split("#", 1)[0].split()
        if not tokens:
            continue  # blank or comment-only line
        try:
            _execute(book, tokens, out)
        except ValueError as exc:  # CommandError and both engine errors
            out.write(f"ERROR line={line_no} {exc}\n")


def main(argv: list[str]) -> int:
    """Returns the exit code."""
    if len(argv) != 1:
        print("usage: python -m orderbook <file>", file=sys.stderr)
        return 2
    try:
        with open(argv[0], encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError as exc:
        print(f"cannot read {argv[0]!r}: {exc}", file=sys.stderr)
        return 2
    run(lines, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
