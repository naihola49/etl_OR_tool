"""Tests for margin detection and selling-price roll-forward."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from pipeline.extract import extract_sheet
from pipeline.margin import (
    DEFAULT_MIN_MARGIN,
    MarginError,
    initial_selling_price,
    next_selling_price,
    roll_forward_prices,
)
from pipeline.schemas import CommodityPrice
from pipeline.transform import transform_sheet

REPO_ROOT = Path(__file__).resolve().parents[1]
INBOX = REPO_ROOT / "data" / "inbox"
COMMODITY = "20811"
UNIT = "EA"
PERIODS = ("2009-10", "2009-11", "2009-12", "2010-01")


def _price(period: str, unit_price: str, commodity: str = "20811") -> CommodityPrice:
    return CommodityPrice(
        sheet_id=period,
        period=period,
        commodity=commodity,
        unit_of_measure="EA",
        unit_of_measure_desc="Each",
        observation_count=1,
        unit_price=Decimal(unit_price),
    )


def test_roll_forward_uses_finalized_selling_price_in_the_next_period() -> None:
    history = roll_forward_prices(
        (
            _price("2009-10", "10"),
            _price("2009-11", "12"),
            _price("2009-12", "12"),
        )
    )

    assert history[0].selling_price == Decimal("12.5")
    assert history[1].price_changed is True
    assert history[1].selling_price == Decimal("15")
    assert history[2].previous_selling_price == Decimal("15")
    assert history[2].previous_vendor_price == Decimal("12")
    assert history[2].selling_price == Decimal("15")
    assert history[2].price_changed is False


def test_roll_forward_rejects_mixed_units() -> None:
    prices = (
        _price("2009-10", "10"),
        CommodityPrice(
            sheet_id="2009-11",
            period="2009-11",
            commodity="20811",
            unit_of_measure="DOL",
            unit_of_measure_desc="Dollar",
            observation_count=1,
            unit_price=Decimal("10"),
        ),
    )

    with pytest.raises(MarginError, match="one commodity and one unit"):
        roll_forward_prices(prices)


def test_initial_selling_price_uses_starting_margin() -> None:
    assert initial_selling_price(Decimal("10"), Decimal("0.20")) == Decimal("12.5")


def test_unprofitable_flag_when_current_margin_is_at_or_below_minimum() -> None:
    # October: p0 = 10, s0 = 12.5, d0 = 0.20. d_min = 0.10.
    previous_selling_price = Decimal("12.5")
    previous_vendor_price = Decimal("10")

    # p1 = 12: d1 = (12.5 - 12) / 12.5 = 0.04. 0.04 <= 0.10, so flag.
    # d1 < d0, so s1 = 12 / (1 - 0.20) = 15.
    selling_price, previous_margin, current_margin, price_changed, unprofitable = (
        next_selling_price(
            previous_selling_price,
            previous_vendor_price,
            Decimal("12"),
        )
    )
    assert previous_margin == Decimal("0.20")
    assert current_margin == Decimal("0.04")
    assert current_margin <= DEFAULT_MIN_MARGIN
    assert unprofitable is True
    assert price_changed is True
    assert selling_price == Decimal("15")

    # p1 = 11.25: d1 = (12.5 - 11.25) / 12.5 = 0.10. Boundary is unprofitable.
    (
        _selling_price,
        _previous_margin,
        boundary_margin,
        _price_changed,
        boundary_unprofitable,
    ) = next_selling_price(
        previous_selling_price,
        previous_vendor_price,
        Decimal("11.25"),
    )
    assert boundary_margin == Decimal("0.10")
    assert boundary_unprofitable is True

    # p1 = 11: d1 = (12.5 - 11) / 12.5 = 0.12. Margin eroded, still above d_min.
    (
        recovered_selling_price,
        _previous_margin,
        eroded_margin,
        eroded_price_changed,
        eroded_unprofitable,
    ) = next_selling_price(
        previous_selling_price,
        previous_vendor_price,
        Decimal("11"),
    )
    assert eroded_margin == Decimal("0.12")
    assert eroded_unprofitable is False
    assert eroded_price_changed is True
    assert recovered_selling_price == Decimal("13.75")

    history = roll_forward_prices(
        (
            _price("2009-10", "10"),
            _price("2009-11", "12"),
            _price("2009-12", "12"),
        )
    )
    assert history[0].unprofitable is False
    assert history[1].unprofitable is True
    assert history[1].current_margin == Decimal("0.04")
    # After November restores s to 15, December d = (15 - 12) / 15 = 0.20.
    assert history[2].unprofitable is False
    assert history[2].current_margin == Decimal("0.20")


@pytest.mark.skipif(
    not all((INBOX / f"{period}.csv").is_file() for period in PERIODS),
    reason="inbox sheets for 2009-10 through 2010-01 are required",
)
def test_known_three_month_price_change_matches_hand_calculation() -> None:
    # Hand calculation for top commodity 20811, Application Software, EA.
    # Starting margin d0 = 0.20. Selling price is not in the procurement data,
    # so October initializes s from p / (1 - 0.20).
    #
    # 2009-10: p0 = 287.78
    #   s0 = 287.78 / 0.80 = 359.725
    #
    # 2009-11: p1 = 287.78
    #   d0 = (359.725 - 287.78) / 359.725 = 0.20
    #   d1 = (359.725 - 287.78) / 359.725 = 0.20
    #   d1 >= d0, so s1 = 359.725
    #
    # 2009-12: p2 = 249
    #   d1 = (359.725 - 287.78) / 359.725 = 0.20
    #   d2 = (359.725 - 249) / 359.725 = 0.3078045729376607130446869136
    #   d2 >= d1, so s2 = 359.725
    #   previous vendor price rolls forward to 249
    #
    # 2010-01: p3 = 289.405
    #   d2 = (359.725 - 249) / 359.725 = 0.3078045729376607130446869136
    #   d3 = (359.725 - 289.405) / 359.725 = 0.1954826603655570227256932379
    #   d3 < d2, so s3 = 289.405 / (1 - d2) = 418.0972434738955823293172691
    #
    # If January still used the outdated October/November vendor price 287.78:
    #   d_prev = 0.20
    #   s3 = 289.405 / 0.80 = 361.75625
    prices = []
    for period in PERIODS:
        extracted = extract_sheet(INBOX / f"{period}.csv", sheet_id=period)
        transformed = transform_sheet(
            extracted.sheet_id,
            extracted.records,
            commodities={COMMODITY},
        )
        match = [price for price in transformed.prices if price.unit_of_measure == UNIT]
        assert len(match) == 1
        prices.append(match[0])

    history = roll_forward_prices(prices)
    january = history[-1]
    expected_selling_price = Decimal("418.0972434738955823293172691")
    outdated_selling_price = Decimal("361.75625")

    assert january.period == "2010-01"
    assert january.previous_vendor_price == Decimal("249")
    assert january.previous_selling_price == Decimal("359.725")
    assert abs(january.selling_price - expected_selling_price) < Decimal("0.000001")
    assert abs(january.selling_price - outdated_selling_price) > Decimal("1")
