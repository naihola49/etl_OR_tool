"""Detect margin erosion and roll finalized selling prices forward.

Vendor prices come from transform. Selling prices are not in the
procurement sheets, so the first period initializes s from p and a
starting margin. Each later period uses the previous period's finalized
selling price and vendor price.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from pipeline.schemas import CommodityPrice

DEFAULT_STARTING_MARGIN = Decimal("0.20")
DEFAULT_MIN_MARGIN = Decimal("0.10")


class MarginError(ValueError):
    """Raised when a margin series cannot be evaluated."""


@dataclass(frozen=True)
class MarginPeriod:
    period: str
    commodity: str
    unit_of_measure: str
    vendor_price: Decimal
    previous_vendor_price: Decimal | None
    previous_selling_price: Decimal
    selling_price: Decimal
    previous_margin: Decimal | None
    current_margin: Decimal | None
    price_changed: bool
    unprofitable: bool


def initial_selling_price(
    vendor_price: Decimal,
    starting_margin: Decimal = DEFAULT_STARTING_MARGIN,
) -> Decimal:
    if vendor_price <= 0:
        raise MarginError("vendor_price must be positive")
    if starting_margin <= 0 or starting_margin >= 1:
        raise MarginError("starting_margin must be between 0 and 1")
    return vendor_price / (1 - starting_margin)


def margin(selling_price: Decimal, vendor_price: Decimal) -> Decimal:
    if selling_price <= 0:
        raise MarginError("selling_price must be positive")
    return (selling_price - vendor_price) / selling_price


def next_selling_price(
    previous_selling_price: Decimal,
    previous_vendor_price: Decimal,
    vendor_price: Decimal,
    min_margin: Decimal = DEFAULT_MIN_MARGIN,
) -> tuple[Decimal, Decimal, Decimal, bool, bool]:
    previous_margin = margin(previous_selling_price, previous_vendor_price)
    current_margin = margin(previous_selling_price, vendor_price)
    unprofitable = current_margin <= min_margin
    if current_margin >= previous_margin:
        return (
            previous_selling_price,
            previous_margin,
            current_margin,
            False,
            unprofitable,
        )
    selling_price = vendor_price / (1 - previous_margin)
    return selling_price, previous_margin, current_margin, True, unprofitable


def roll_forward_prices(
    prices: Sequence[CommodityPrice],
    starting_margin: Decimal = DEFAULT_STARTING_MARGIN,
    min_margin: Decimal = DEFAULT_MIN_MARGIN,
) -> tuple[MarginPeriod, ...]:
    if not prices:
        raise MarginError("at least one commodity price is required")

    ordered = tuple(sorted(prices, key=lambda price: price.period))
    first = ordered[0]
    _require_same_series(ordered)

    selling_price = initial_selling_price(first.unit_price, starting_margin)
    history = [
        MarginPeriod(
            period=first.period,
            commodity=first.commodity,
            unit_of_measure=first.unit_of_measure,
            vendor_price=first.unit_price,
            previous_vendor_price=None,
            previous_selling_price=selling_price,
            selling_price=selling_price,
            previous_margin=None,
            current_margin=margin(selling_price, first.unit_price),
            price_changed=False,
            unprofitable=False,
        )
    ]

    previous_vendor_price = first.unit_price
    previous_selling_price = selling_price
    for price in ordered[1:]:
        (
            selling_price,
            previous_margin,
            current_margin,
            price_changed,
            unprofitable,
        ) = next_selling_price(
            previous_selling_price,
            previous_vendor_price,
            price.unit_price,
            min_margin=min_margin,
        )
        history.append(
            MarginPeriod(
                period=price.period,
                commodity=price.commodity,
                unit_of_measure=price.unit_of_measure,
                vendor_price=price.unit_price,
                previous_vendor_price=previous_vendor_price,
                previous_selling_price=previous_selling_price,
                selling_price=selling_price,
                previous_margin=previous_margin,
                current_margin=current_margin,
                price_changed=price_changed,
                unprofitable=unprofitable,
            )
        )
        previous_vendor_price = price.unit_price
        previous_selling_price = selling_price

    return tuple(history)


def _require_same_series(prices: Sequence[CommodityPrice]) -> None:
    commodity = prices[0].commodity
    unit = prices[0].unit_of_measure
    periods = [price.period for price in prices]
    if len(periods) != len(set(periods)):
        raise MarginError("each period must appear once in a margin series")
    for price in prices:
        if price.commodity != commodity or price.unit_of_measure != unit:
            raise MarginError("margin series must use one commodity and one unit")
        if price.unit_price <= 0:
            raise MarginError("vendor_price must be positive")
