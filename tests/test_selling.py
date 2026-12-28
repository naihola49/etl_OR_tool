"""Tests for persisted selling prices and period roll-forward."""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

import pytest

from pipeline.extract import extract_sheet
from pipeline.schemas import CommodityPrice
from pipeline.selling import read_selling_price, score_period
from pipeline.transform import transform_sheet

REPO_ROOT = Path(__file__).resolve().parents[1]
INBOX = REPO_ROOT / "data" / "inbox"
COMMODITY = "20811"
UNIT = "EA"
PERIODS = ("2009-10", "2009-11", "2009-12", "2010-01")


def _price(period: str, unit_price: str) -> CommodityPrice:
    return CommodityPrice(
        sheet_id=period,
        period=period,
        commodity="20811",
        unit_of_measure="EA",
        unit_of_measure_desc="Each",
        observation_count=1,
        unit_price=Decimal(unit_price),
    )


def _write_template(path: Path, rows: list[tuple[str, str]]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "commodity",
                "unit_of_measure",
                "period",
                "vendor_price",
            ],
        )
        writer.writeheader()
        for period, vendor_price in rows:
            writer.writerow(
                {
                    "commodity": "20811",
                    "unit_of_measure": "EA",
                    "period": period,
                    "vendor_price": vendor_price,
                }
            )
    return path


def test_first_period_initializes_selling_price_from_the_template(
    tmp_path: Path,
) -> None:
    database = tmp_path / "warehouse.duckdb"
    template = _write_template(tmp_path / "template.csv", [("2009-10", "10")])

    scored = score_period(
        database,
        "2009-10",
        (_price("2009-10", "99"),),
        template,
    )
    stored = read_selling_price(database, "2009-10", "20811", "EA")

    assert scored[0].vendor_price == Decimal("10")
    assert scored[0].selling_price == Decimal("12.5")
    assert stored is not None
    assert stored.selling_price == Decimal("12.5")
    assert stored.previous_vendor_price is None


def test_later_period_rolls_forward_persisted_selling_price(tmp_path: Path) -> None:
    database = tmp_path / "warehouse.duckdb"
    template = _write_template(
        tmp_path / "template.csv",
        [("2009-10", "10"), ("2009-11", "8")],
    )

    score_period(database, "2009-10", (_price("2009-10", "10"),), template)
    scored = score_period(database, "2009-11", (_price("2009-11", "8"),), template)
    stored = read_selling_price(database, "2009-11", "20811", "EA")

    assert scored[0].previous_selling_price == Decimal("12.5")
    assert scored[0].previous_vendor_price == Decimal("10")
    assert scored[0].selling_price == Decimal("12.5")
    assert scored[0].price_changed is False
    assert stored is not None
    assert stored.selling_price == Decimal("12.5")


def test_rolled_forward_price_is_used_after_a_selling_price_change(
    tmp_path: Path,
) -> None:
    database = tmp_path / "warehouse.duckdb"
    template = _write_template(
        tmp_path / "template.csv",
        [("2009-10", "10"), ("2009-11", "12"), ("2009-12", "12")],
    )

    score_period(database, "2009-10", (_price("2009-10", "10"),), template)
    november = score_period(database, "2009-11", (_price("2009-11", "12"),), template)
    december = score_period(database, "2009-12", (_price("2009-12", "12"),), template)

    assert november[0].selling_price == Decimal("15")
    assert december[0].previous_selling_price == Decimal("15")
    assert december[0].previous_vendor_price == Decimal("12")
    assert december[0].selling_price == Decimal("15")


def test_known_three_month_price_change_rolls_forward_from_storage(
    tmp_path: Path,
) -> None:
    if not all((INBOX / f"{period}.csv").is_file() for period in PERIODS):
        pytest.skip("inbox sheets for 2009-10 through 2010-01 are required")

    # Same 20811 EA hand calculation as the in-memory margin test.
    # January must use the persisted December vendor price 249 and
    # selling price 359.725, which yields 418.0972434738955823293172691.
    database = tmp_path / "warehouse.duckdb"
    template_rows: list[tuple[str, str]] = []
    monthly_prices: dict[str, CommodityPrice] = {}
    for period in PERIODS:
        extracted = extract_sheet(INBOX / f"{period}.csv", sheet_id=period)
        transformed = transform_sheet(
            extracted.sheet_id,
            extracted.records,
            commodities={COMMODITY},
        )
        match = [price for price in transformed.prices if price.unit_of_measure == UNIT]
        assert len(match) == 1
        monthly_prices[period] = match[0]
        template_rows.append((period, str(match[0].unit_price)))

    template = _write_template(tmp_path / "template.csv", template_rows)
    january = None
    for period in PERIODS:
        scored = score_period(
            database,
            period,
            (monthly_prices[period],),
            template,
        )
        january = scored[0]

    stored = read_selling_price(database, "2010-01", COMMODITY, UNIT)
    expected_selling_price = Decimal("418.0972434738955823293172691")

    assert january is not None
    assert stored is not None
    assert january.previous_vendor_price == Decimal("249")
    assert january.previous_selling_price == Decimal("359.725")
    assert abs(january.selling_price - expected_selling_price) < Decimal("0.000001")
    assert abs(stored.selling_price - expected_selling_price) < Decimal("0.000001")
