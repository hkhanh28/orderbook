"""Exceptions raised by the order books."""


class InvalidOrderError(ValueError):
    """Malformed input: non-positive or non-int id/price/quantity, or a bad side."""


class DuplicateOrderIdError(ValueError):
    """Order id already used on this book (cancelled and filled ids count too)."""
