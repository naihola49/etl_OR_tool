"""Transform JSON and DuckDB must store the same vendor price p_i.

Scoring can read either source only if load persists the transformed
unit price. Warehouse decimals may truncate, so prices must agree
within 4 decimal places.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import duckdb

from pipeline.extract import extract_sheet
from pipeline.load import load_transformed_sheet
from pipeline.staging import (
    read_transform_result,
    transformed_result_path,
    write_transform_result,
)
from pipeline.transform import transform_sheet


def _warehouse_prices(
    database: Path, sheet_id: str
) -> list[tuple[str, str, str, Decimal]]:
    connection = duckdb.connect(str(database), read_only=True)
    try:
        rows = connection.execute(
            """
            SELECT period, commodity, unit_of_measure, unit_price
            FROM commodity_prices
            WHERE sheet_id = ?
            ORDER BY period, commodity, unit_of_measure
            """,
            [sheet_id],
        ).fetchall()
    finally:
        connection.close()
    return [
        (str(period), str(commodity), str(unit), Decimal(str(unit_price)))
        for period, commodity, unit, unit_price in rows
    ]


def _json_prices(path: Path) -> list[tuple[str, str, str, Decimal]]:
    transformed = read_transform_result(path)
    return [
        (
            price.period,
            price.commodity,
            price.unit_of_measure,
            price.unit_price,
        )
        for price in sorted(
            transformed.prices,
            key=lambda price: (
                price.period,
                price.commodity,
                price.unit_of_measure,
            ),
        )
    ]


def test_loaded_warehouse_pi_matches_transform_json(
    write_sheet, make_row, tmp_path: Path
) -> None:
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
                QUANTITY="2",
                UNIT_OF_MEASURE="CUYD",
                UNIT_OF_MEAS_DESC="Cubic Yard",
                UNIT_PRICE="40.00",
                ITM_TOT_AM="80.00",
                PURCHASE_ORDER="PO3",
            ),
            make_row(
                COMMODITY="75077",
                QUANTITY="10",
                UNIT_OF_MEASURE="TON",
                UNIT_OF_MEAS_DESC="Ton",
                UNIT_PRICE="10.50",
                ITM_TOT_AM="105.00",
                PURCHASE_ORDER="PO4",
            ),
        ]
    )
    extracted = extract_sheet(source, sheet_id="2009-10")
    transformed = transform_sheet(extracted.sheet_id, extracted.records)
    transform_path = transformed_result_path(tmp_path, "2009-10")
    write_transform_result(transformed, transform_path)
    database = tmp_path / "warehouse.duckdb"

    load_transformed_sheet(database, transform_path)

    json_prices = _json_prices(transform_path)
    warehouse_prices = _warehouse_prices(database, "2009-10")

    assert json_prices
    assert len(json_prices) == len(warehouse_prices)
    for json_price, warehouse_price in zip(json_prices, warehouse_prices, strict=True):
        assert json_price[:3] == warehouse_price[:3]
        assert abs(json_price[3] - warehouse_price[3]) < Decimal("0.0001")
