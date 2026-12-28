"""Tests for loading transformed commodity prices into DuckDB."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from pipeline.extract import extract_sheet
from pipeline.load import LoadError, load_sheet, load_transformed_sheet
from pipeline.schemas import CommodityPrice, TransformResult
from pipeline.staging import transformed_result_path, write_transform_result
from pipeline.transform import transform_sheet


def _prices(database: Path, sheet_id: str | None = None) -> list[tuple[object, ...]]:
    connection = duckdb.connect(str(database), read_only=True)
    try:
        if sheet_id is None:
            rows = connection.execute(
                """
                SELECT sheet_id, period, commodity, unit_of_measure,
                       observation_count, unit_price
                FROM commodity_prices
                ORDER BY sheet_id, commodity, unit_of_measure
                """
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT sheet_id, period, commodity, unit_of_measure,
                       observation_count, unit_price
                FROM commodity_prices
                WHERE sheet_id = ?
                ORDER BY commodity, unit_of_measure
                """,
                [sheet_id],
            ).fetchall()
    finally:
        connection.close()
    return rows


def test_load_writes_transformed_prices(write_sheet, make_row, tmp_path: Path) -> None:
    source = write_sheet(
        [
            make_row(UNIT_PRICE="10.00", ITM_TOT_AM="30.00"),
            make_row(
                UNIT_PRICE="30.00",
                ITM_TOT_AM="90.00",
                PURCHASE_ORDER="PO2",
            ),
            make_row(
                UNIT_PRICE="20.00",
                ITM_TOT_AM="60.00",
                PURCHASE_ORDER="PO3",
            ),
        ]
    )
    extracted = extract_sheet(source, sheet_id="2009-10")
    transformed = transform_sheet(extracted.sheet_id, extracted.records)
    database = tmp_path / "warehouse.duckdb"

    load_sheet(database, transformed)

    rows = _prices(database, "2009-10")
    assert len(rows) == 1
    sheet_id, period, commodity, unit, observation_count, unit_price = rows[0]
    assert sheet_id == "2009-10"
    assert period == "2009-10"
    assert commodity == "20072421013"
    assert unit == "EA"
    assert observation_count == 3
    assert Decimal(str(unit_price)) == Decimal("20.00")


def test_load_writes_conversion_flagged(write_sheet, make_row, tmp_path: Path) -> None:
    source = write_sheet(
        [
            make_row(
                COMMODITY="20811",
                QUANTITY="1",
                UNIT_OF_MEASURE="EA",
                UNIT_OF_MEAS_DESC="Each",
                UNIT_PRICE="10.00",
                ITM_TOT_AM="10.00",
            ),
            make_row(
                COMMODITY="20811",
                QUANTITY="1",
                UNIT_OF_MEASURE="PK",
                UNIT_OF_MEAS_DESC="Pack",
                UNIT_PRICE="100.00",
                ITM_TOT_AM="100.00",
                PURCHASE_ORDER="PO2",
            ),
            make_row(
                COMMODITY="75077",
                QUANTITY="2000",
                UNIT_OF_MEASURE="LB",
                UNIT_OF_MEAS_DESC="Pound",
                UNIT_PRICE="0.01",
                ITM_TOT_AM="20.00",
                PURCHASE_ORDER="PO3",
            ),
        ]
    )
    extracted = extract_sheet(source, sheet_id="2009-10")
    transformed = transform_sheet(extracted.sheet_id, extracted.records)
    database = tmp_path / "warehouse.duckdb"

    load_sheet(database, transformed)

    connection = duckdb.connect(str(database), read_only=True)
    try:
        rows = connection.execute(
            """
            SELECT commodity, unit_of_measure, unit_price, conversion_flagged
            FROM commodity_prices
            WHERE sheet_id = ?
            ORDER BY commodity, unit_of_measure
            """,
            ["2009-10"],
        ).fetchall()
    finally:
        connection.close()

    assert [
        (commodity, unit, Decimal(str(unit_price)), bool(flagged))
        for commodity, unit, unit_price, flagged in rows
    ] == [
        ("20811", "EA", Decimal("10.00"), True),
        ("75077", "TON", Decimal("20.00"), False),
    ]
    assert transformed.prices[0].conversion_flagged is True
    assert transformed.prices[1].conversion_flagged is False


def test_load_replaces_a_sheet_on_retry(tmp_path: Path) -> None:
    database = tmp_path / "warehouse.duckdb"
    first = TransformResult(
        sheet_id="2009-10",
        prices=(
            CommodityPrice(
                sheet_id="2009-10",
                period="2009-10",
                commodity="28586",
                unit_of_measure="EA",
                unit_of_measure_desc="Each",
                observation_count=1,
                unit_price=Decimal("10.00"),
            ),
        ),
        excluded_count=0,
    )
    second = TransformResult(
        sheet_id="2009-10",
        prices=(
            CommodityPrice(
                sheet_id="2009-10",
                period="2009-10",
                commodity="28586",
                unit_of_measure="EA",
                unit_of_measure_desc="Each",
                observation_count=2,
                unit_price=Decimal("12.50"),
            ),
        ),
        excluded_count=1,
    )

    load_sheet(database, first)
    load_sheet(database, second)

    rows = _prices(database, "2009-10")
    assert len(rows) == 1
    assert rows[0][4] == 2
    assert Decimal(str(rows[0][5])) == Decimal("12.50")


def test_load_keeps_other_sheets(tmp_path: Path) -> None:
    database = tmp_path / "warehouse.duckdb"
    load_sheet(
        database,
        TransformResult(
            sheet_id="2009-10",
            prices=(
                CommodityPrice(
                    sheet_id="2009-10",
                    period="2009-10",
                    commodity="28586",
                    unit_of_measure="EA",
                    unit_of_measure_desc="Each",
                    observation_count=1,
                    unit_price=Decimal("10.00"),
                ),
            ),
            excluded_count=0,
        ),
    )
    load_sheet(
        database,
        TransformResult(
            sheet_id="2009-11",
            prices=(
                CommodityPrice(
                    sheet_id="2009-11",
                    period="2009-11",
                    commodity="28586",
                    unit_of_measure="EA",
                    unit_of_measure_desc="Each",
                    observation_count=1,
                    unit_price=Decimal("11.00"),
                ),
            ),
            excluded_count=0,
        ),
    )

    rows = _prices(database)
    assert [(row[0], Decimal(str(row[5]))) for row in rows] == [
        ("2009-10", Decimal("10.00")),
        ("2009-11", Decimal("11.00")),
    ]


def test_load_transformed_sheet_reads_json(
    write_sheet, make_row, tmp_path: Path
) -> None:
    source = write_sheet([make_row(UNIT_PRICE="15.00", ITM_TOT_AM="45.00")])
    extracted = extract_sheet(source, sheet_id="2009-10")
    transformed = transform_sheet(extracted.sheet_id, extracted.records)
    transform_path = transformed_result_path(tmp_path, "2009-10")
    write_transform_result(transformed, transform_path)
    database = tmp_path / "warehouse.duckdb"

    loaded = load_transformed_sheet(database, transform_path)

    assert loaded == transformed
    rows = _prices(database, "2009-10")
    assert len(rows) == 1
    assert Decimal(str(rows[0][5])) == Decimal("15.00")


def test_load_rejects_mismatched_price_sheet_id(tmp_path: Path) -> None:
    database = tmp_path / "warehouse.duckdb"
    result = TransformResult(
        sheet_id="2009-10",
        prices=(
            CommodityPrice(
                sheet_id="2009-11",
                period="2009-11",
                commodity="28586",
                unit_of_measure="EA",
                unit_of_measure_desc="Each",
                observation_count=1,
                unit_price=Decimal("10.00"),
            ),
        ),
        excluded_count=0,
    )

    with pytest.raises(LoadError, match="does not match"):
        load_sheet(database, result)
