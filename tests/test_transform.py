"""Tests for commodity price transformation."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from pipeline.schemas import ExtractedPurchaseLine
from pipeline.transform import transform_sheet


def _line(
    *,
    commodity: str = "28586",
    quantity: str = "1",
    unit: str | None = "EA",
    unit_desc: str | None = "Each",
    price: str = "10",
    award: date = date(2009, 10, 12),
    row_number: int = 2,
) -> ExtractedPurchaseLine:
    return ExtractedPurchaseLine(
        sheet_id="2009-10",
        source_row_number=row_number,
        commodity=commodity,
        quantity=Decimal(quantity),
        unit_of_measure=unit,
        unit_of_measure_desc=unit_desc,
        unit_price=Decimal(price),
        item_total_amount=Decimal(price),
        award_date=award,
        vendor_code="V1",
        purchase_order="PO1",
        extracted_at=datetime(2026, 12, 22, tzinfo=UTC),
    )


def test_transform_uses_median_price_for_one_unit() -> None:
    result = transform_sheet(
        "2009-10",
        (
            _line(price="10"),
            _line(price="30", row_number=3),
            _line(price="20", row_number=4),
        ),
    )

    assert result.excluded_count == 0
    assert len(result.prices) == 1
    price = result.prices[0]
    assert price.period == "2009-10"
    assert price.commodity == "28586"
    assert price.unit_of_measure == "EA"
    assert price.observation_count == 3
    assert price.unit_price == Decimal("20")


def test_transform_keeps_each_unit_separate() -> None:
    result = transform_sheet(
        "2009-10",
        (
            _line(unit="EA", price="10"),
            _line(unit="TON", unit_desc="Ton", price="100", row_number=3),
        ),
    )

    assert [(price.unit_of_measure, price.unit_price) for price in result.prices] == [
        ("EA", Decimal("10")),
        ("TON", Decimal("100")),
    ]


def test_transform_converts_fabricated_pack_units_and_flags_them() -> None:
    result = transform_sheet(
        "2009-10",
        (
            _line(commodity="20811", unit="EA", price="10"),
            _line(
                commodity="20811",
                unit="UNIT",
                unit_desc="Unit",
                price="12",
                row_number=3,
            ),
            _line(
                commodity="20811",
                unit="PK",
                unit_desc="Pack",
                price="100",
                row_number=4,
            ),
        ),
    )

    assert result.excluded_count == 0
    assert len(result.prices) == 1
    price = result.prices[0]
    assert price.unit_of_measure == "EA"
    assert price.observation_count == 3
    assert price.unit_price == Decimal("10")
    assert price.conversion_flagged is True


def test_transform_converts_mass_units_to_tons() -> None:
    result = transform_sheet(
        "2009-10",
        (
            _line(
                commodity="75077",
                unit="TON",
                unit_desc="Ton",
                price="20",
            ),
            _line(
                commodity="75077",
                quantity="2000",
                unit="LB",
                unit_desc="Pound",
                price="0.01",
                row_number=3,
            ),
            _line(
                commodity="75077",
                unit="SACK",
                unit_desc="sack",
                price="0.94",
                row_number=4,
            ),
        ),
    )

    assert len(result.prices) == 1
    price = result.prices[0]
    assert price.unit_of_measure == "TON"
    assert price.observation_count == 3
    assert price.unit_price == Decimal("20")
    assert price.conversion_flagged is True


def test_transform_converts_leftover_units_onto_the_commodity_standard() -> None:
    result = transform_sheet(
        "2009-10",
        (
            _line(
                commodity="75077",
                unit="TON",
                unit_desc="Ton",
                price="10.50",
            ),
            _line(
                commodity="75077",
                quantity="2",
                unit="CUYD",
                unit_desc="Cubic Yard",
                price="40.00",
                row_number=3,
            ),
            _line(
                commodity="20811",
                unit="DOL",
                unit_desc="Dollar",
                price="6800",
                row_number=4,
            ),
            _line(commodity="20811", unit="EA", price="12", row_number=5),
            _line(
                commodity="72582",
                quantity="20",
                unit="FT",
                unit_desc="Foot",
                price="5",
                row_number=6,
            ),
        ),
    )

    software, radio, sand = result.prices
    converted_cuyd_price = Decimal("40.00") / Decimal("1.4")
    assert [
        (price.commodity, price.unit_of_measure, price.conversion_flagged)
        for price in result.prices
    ] == [
        ("20811", "EA", True),
        ("72582", "EA", True),
        ("75077", "TON", True),
    ]
    assert software.unit_price == Decimal("3406")
    assert radio.unit_price == Decimal("50")
    assert sand.unit_price == (Decimal("10.50") + converted_cuyd_price) / 2


def test_transform_excludes_unpriced_rows_and_other_commodities() -> None:
    result = transform_sheet(
        "2009-10",
        (
            _line(price="12"),
            _line(quantity="0", price="0", unit=None, row_number=3),
            _line(commodity="54523", price="80", row_number=4),
        ),
        commodities={"28586"},
    )

    assert result.excluded_count == 2
    assert len(result.prices) == 1
    assert result.prices[0].commodity == "28586"
    assert result.prices[0].unit_price == Decimal("12")
