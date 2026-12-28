"""Tests for the extract-to-transform handoff.

Transform must be able to run from extract records alone. These tests
start from a CSV sheet, extract it, and assert the prices transform
produces from that extract result.
"""

from __future__ import annotations

from decimal import Decimal

import duckdb

from pipeline.extract import extract_sheet
from pipeline.load import load_transformed_sheet
from pipeline.schemas import ExtractedPurchaseLine
from pipeline.staging import (
    extracted_result_path,
    read_extract_result,
    transformed_result_path,
    write_extract_result,
    write_transform_result,
)
from pipeline.transform import transform_sheet


def test_transform_consumes_extract_records_without_the_source_csv(
    write_sheet, make_row
) -> None:
    source = write_sheet(
        [
            make_row(
                COMMODITY="28586",
                QUANTITY="2",
                UNIT_PRICE="10.00",
                ITM_TOT_AM="20.00",
            ),
            make_row(
                COMMODITY="28586",
                QUANTITY="1",
                UNIT_PRICE="30.00",
                ITM_TOT_AM="30.00",
                PURCHASE_ORDER="PO2",
            ),
            make_row(
                COMMODITY="28586",
                QUANTITY="1",
                UNIT_PRICE="20.00",
                ITM_TOT_AM="20.00",
                PURCHASE_ORDER="PO3",
            ),
        ]
    )

    extracted = extract_sheet(source, sheet_id="2009-10")
    transformed = transform_sheet(extracted.sheet_id, extracted.records)

    assert extracted.rejects == ()
    assert all(
        isinstance(record, ExtractedPurchaseLine) for record in extracted.records
    )
    assert len(transformed.prices) == 1
    price = transformed.prices[0]
    assert price.sheet_id == extracted.sheet_id
    assert price.period == "2009-10"
    assert price.commodity == "28586"
    assert price.unit_of_measure == "EA"
    assert price.observation_count == 3
    assert price.unit_price == Decimal("20.00")


def test_extract_keeps_lump_sum_rows_and_transform_excludes_them(
    write_sheet, make_row
) -> None:
    source = write_sheet(
        [
            make_row(
                COMMODITY="2075557",
                QUANTITY="0",
                UNIT_OF_MEASURE="",
                UNIT_OF_MEAS_DESC="",
                UNIT_PRICE="0",
                ITM_TOT_AM="192.57",
            ),
            make_row(
                COMMODITY="2075557",
                QUANTITY="4",
                UNIT_OF_MEASURE="EA",
                UNIT_OF_MEAS_DESC="Each",
                UNIT_PRICE="12.50",
                ITM_TOT_AM="50.00",
                PURCHASE_ORDER="PO2",
            ),
        ]
    )

    extracted = extract_sheet(source, sheet_id="2009-10")
    transformed = transform_sheet(extracted.sheet_id, extracted.records)

    assert len(extracted.records) == 2
    assert extracted.records[0].quantity == Decimal("0")
    assert extracted.records[0].unit_of_measure is None
    assert transformed.excluded_count == 1
    assert len(transformed.prices) == 1
    assert transformed.prices[0].observation_count == 1
    assert transformed.prices[0].unit_price == Decimal("12.50")


def test_extract_rejects_do_not_enter_transform(write_sheet, make_row) -> None:
    source = write_sheet(
        [
            make_row(COMMODITY="28586", UNIT_PRICE="15.00", ITM_TOT_AM="45.00"),
            make_row(
                COMMODITY="28586",
                QUANTITY="",
                UNIT_PRICE="",
                UNIT_OF_MEASURE="",
                ITM_TOT_AM="354.36",
            ),
        ]
    )

    extracted = extract_sheet(source, sheet_id="2026-09")
    transformed = transform_sheet(extracted.sheet_id, extracted.records)

    assert len(extracted.records) == 1
    assert len(extracted.rejects) == 1
    assert extracted.rejects[0].reason == "missing quantity"
    assert transformed.excluded_count == 0
    assert len(transformed.prices) == 1
    assert transformed.prices[0].unit_price == Decimal("15.00")


def test_extract_keeps_source_units_and_transform_converts_leftovers(
    write_sheet, make_row
) -> None:
    source = write_sheet(
        [
            make_row(
                COMMODITY="75077",
                QUANTITY="10",
                UNIT_OF_MEASURE="TON",
                UNIT_OF_MEAS_DESC="Ton",
                UNIT_PRICE="10.50",
                ITM_TOT_AM="105.00",
            ),
            make_row(
                COMMODITY="75077",
                QUANTITY="2",
                UNIT_OF_MEASURE="CUYD",
                UNIT_OF_MEAS_DESC="Cubic Yard",
                UNIT_PRICE="40.00",
                ITM_TOT_AM="80.00",
                PURCHASE_ORDER="PO2",
            ),
        ]
    )

    extracted = extract_sheet(source, sheet_id="2009-10")
    transformed = transform_sheet(extracted.sheet_id, extracted.records)
    converted_cuyd_price = Decimal("40.00") / Decimal("1.4")

    assert [record.unit_of_measure for record in extracted.records] == ["TON", "CUYD"]
    assert extracted.records[1].unit_price == Decimal("40.00")
    assert len(transformed.prices) == 1
    assert transformed.prices[0].unit_of_measure == "TON"
    assert transformed.prices[0].observation_count == 2
    assert transformed.prices[0].conversion_flagged is True
    assert (
        transformed.prices[0].unit_price
        == (Decimal("10.50") + converted_cuyd_price) / 2
    )


def test_parsed_extract_values_are_the_values_transform_prices(
    write_sheet, make_row
) -> None:
    source = write_sheet(
        [
            make_row(
                COMMODITY="72582",
                QUANTITY="3,366.3",
                UNIT_PRICE="3.2",
                ITM_TOT_AM="10,772.16",
                AWARD_DATE="10/20/2009",
            )
        ]
    )

    extracted = extract_sheet(source, sheet_id="caller-sheet")
    transformed = transform_sheet(extracted.sheet_id, extracted.records)
    record = extracted.records[0]

    assert record.quantity == Decimal("3366.3")
    assert record.unit_price == Decimal("3.2")
    assert record.award_date.isoformat() == "2009-10-20"
    assert transformed.prices[0].sheet_id == "caller-sheet"
    assert transformed.prices[0].period == "2009-10"
    assert transformed.prices[0].unit_price == record.unit_price


def test_transform_prices_extract_json_after_the_source_csv_is_gone(
    write_sheet, make_row, tmp_path
) -> None:
    source = write_sheet(
        [
            make_row(
                COMMODITY="28586",
                QUANTITY="2",
                UNIT_PRICE="10.00",
                ITM_TOT_AM="20.00",
            ),
            make_row(
                COMMODITY="28586",
                QUANTITY="1",
                UNIT_PRICE="30.00",
                ITM_TOT_AM="30.00",
                PURCHASE_ORDER="PO2",
            ),
            make_row(
                COMMODITY="28586",
                QUANTITY="1",
                UNIT_PRICE="20.00",
                ITM_TOT_AM="20.00",
                PURCHASE_ORDER="PO3",
            ),
        ]
    )

    extracted = extract_sheet(source, sheet_id="2009-10")
    extract_path = extracted_result_path(tmp_path, "2009-10")
    write_extract_result(extracted, extract_path)
    source.unlink()

    loaded = read_extract_result(extract_path)
    transformed = transform_sheet(loaded.sheet_id, loaded.records)

    assert loaded == extracted
    assert len(transformed.prices) == 1
    assert transformed.prices[0].observation_count == 3
    assert transformed.prices[0].unit_price == Decimal("20.00")


def test_load_reads_transform_json_after_earlier_artifacts_are_gone(
    write_sheet, make_row, tmp_path
) -> None:
    source = write_sheet(
        [
            make_row(
                COMMODITY="28586",
                QUANTITY="2",
                UNIT_PRICE="10.00",
                ITM_TOT_AM="20.00",
            ),
            make_row(
                COMMODITY="28586",
                QUANTITY="1",
                UNIT_PRICE="30.00",
                ITM_TOT_AM="30.00",
                PURCHASE_ORDER="PO2",
            ),
            make_row(
                COMMODITY="28586",
                QUANTITY="1",
                UNIT_PRICE="20.00",
                ITM_TOT_AM="20.00",
                PURCHASE_ORDER="PO3",
            ),
            make_row(
                COMMODITY="28586",
                QUANTITY="0",
                UNIT_OF_MEASURE="",
                UNIT_OF_MEAS_DESC="",
                UNIT_PRICE="0",
                ITM_TOT_AM="192.57",
                PURCHASE_ORDER="PO4",
            ),
        ]
    )

    extracted = extract_sheet(source, sheet_id="2009-10")
    extract_path = extracted_result_path(tmp_path, "2009-10")
    write_extract_result(extracted, extract_path)
    source.unlink()

    loaded_extract = read_extract_result(extract_path)
    transformed = transform_sheet(loaded_extract.sheet_id, loaded_extract.records)
    transform_path = transformed_result_path(tmp_path, "2009-10")
    write_transform_result(transformed, transform_path)
    extract_path.unlink()

    database = tmp_path / "warehouse.duckdb"
    loaded_transform = load_transformed_sheet(database, transform_path)

    connection = duckdb.connect(str(database), read_only=True)
    try:
        rows = connection.execute(
            """
            SELECT commodity, unit_of_measure, observation_count, unit_price
            FROM commodity_prices
            WHERE sheet_id = ?
            """,
            ["2009-10"],
        ).fetchall()
        load_row = connection.execute(
            """
            SELECT excluded_count, price_count
            FROM sheet_loads
            WHERE sheet_id = ?
            """,
            ["2009-10"],
        ).fetchone()
    finally:
        connection.close()

    assert loaded_transform == transformed
    assert transformed.excluded_count == 1
    assert rows == [("28586", "EA", 3, Decimal("20.000000"))]
    assert load_row == (1, 1)
