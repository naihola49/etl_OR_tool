"""Tests for JSON staging of extract and transform results."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from pipeline.extract import extract_sheet
from pipeline.staging import (
    StagingError,
    extracted_result_path,
    read_extract_result,
    read_transform_result,
    transformed_result_path,
    write_extract_result,
    write_transform_result,
)
from pipeline.transform import transform_sheet


def test_extract_result_round_trips_through_json(
    write_sheet, make_row, tmp_path: Path
) -> None:
    source = write_sheet(
        [
            make_row(
                QUANTITY="3,366.3",
                UNIT_PRICE="3.2",
                ITM_TOT_AM="10,772.16",
            ),
            make_row(
                QUANTITY="",
                UNIT_PRICE="",
                UNIT_OF_MEASURE="",
                ITM_TOT_AM="354.36",
            ),
        ]
    )
    extracted = extract_sheet(source, sheet_id="2009-10")
    destination = extracted_result_path(tmp_path, "2009-10")

    write_extract_result(extracted, destination)
    loaded = read_extract_result(destination)

    assert loaded == extracted
    payload = json.loads(destination.read_text(encoding="utf-8"))
    assert payload["records"][0]["quantity"] == "3366.3"
    assert payload["records"][0]["unit_price"] == "3.2"
    assert payload["records"][0]["award_date"] == "2009-10-20"
    assert payload["rejects"][0]["reason"] == "missing quantity"


def test_transform_result_round_trips_through_json(
    write_sheet, make_row, tmp_path: Path
) -> None:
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
    destination = transformed_result_path(tmp_path, "2009-10")

    write_transform_result(transformed, destination)
    loaded = read_transform_result(destination)

    assert loaded == transformed
    payload = json.loads(destination.read_text(encoding="utf-8"))
    assert payload["prices"][0]["unit_price"] == "20.00"
    assert payload["excluded_count"] == 0


def test_transform_can_price_a_sheet_from_extract_json_alone(
    write_sheet, make_row, tmp_path: Path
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
    extract_path = extracted_result_path(tmp_path, "2009-10")
    write_extract_result(extracted, extract_path)
    source.unlink()

    loaded = read_extract_result(extract_path)
    transformed = transform_sheet(loaded.sheet_id, loaded.records)
    transform_path = transformed_result_path(tmp_path, "2009-10")
    write_transform_result(transformed, transform_path)
    priced = read_transform_result(transform_path)

    assert len(loaded.records) == 2
    assert loaded.records[0].unit_of_measure is None
    assert priced.excluded_count == 1
    assert len(priced.prices) == 1
    assert priced.prices[0].unit_price == Decimal("12.50")
    assert priced.prices[0].observation_count == 1


def test_converted_transform_prices_round_trip_through_json(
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
    extract_path = extracted_result_path(tmp_path, "2009-10")
    write_extract_result(extracted, extract_path)
    source.unlink()

    loaded = read_extract_result(extract_path)
    extract_payload = json.loads(extract_path.read_text(encoding="utf-8"))
    transformed = transform_sheet(loaded.sheet_id, loaded.records)
    transform_path = transformed_result_path(tmp_path, "2009-10")
    write_transform_result(transformed, transform_path)
    priced = read_transform_result(transform_path)
    payload = json.loads(transform_path.read_text(encoding="utf-8"))

    assert [
        (record.commodity, record.unit_of_measure, record.unit_price)
        for record in loaded.records
    ] == [
        ("20811", "EA", Decimal("10.00")),
        ("20811", "PK", Decimal("100.00")),
        ("75077", "LB", Decimal("0.01")),
    ]
    assert extract_payload["records"][1]["unit_of_measure"] == "PK"
    assert extract_payload["records"][2]["unit_of_measure"] == "LB"
    assert [
        (
            price.commodity,
            price.unit_of_measure,
            price.unit_price,
            price.conversion_flagged,
        )
        for price in priced.prices
    ] == [
        ("20811", "EA", Decimal("10.00"), True),
        ("75077", "TON", Decimal("20.00"), False),
    ]
    assert payload["prices"][0]["unit_of_measure"] == "EA"
    assert Decimal(payload["prices"][0]["unit_price"]) == Decimal("10.00")
    assert payload["prices"][0]["conversion_flagged"] is True
    assert payload["prices"][1]["unit_of_measure"] == "TON"
    assert Decimal(payload["prices"][1]["unit_price"]) == Decimal("20.00")
    assert payload["prices"][1]["conversion_flagged"] is False


def test_read_extract_result_rejects_numeric_decimals(
    write_sheet, make_row, tmp_path: Path
) -> None:
    source = write_sheet([make_row()])
    extracted = extract_sheet(source, sheet_id="2009-10")
    destination = extracted_result_path(tmp_path, "2009-10")
    write_extract_result(extracted, destination)

    payload = json.loads(destination.read_text(encoding="utf-8"))
    payload["records"][0]["unit_price"] = 27.99
    destination.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(StagingError, match="unit_price must be a decimal string"):
        read_extract_result(destination)


def test_read_extract_result_requires_an_existing_file(tmp_path: Path) -> None:
    missing = extracted_result_path(tmp_path, "2009-10")

    with pytest.raises(StagingError, match="Stage result not found"):
        read_extract_result(missing)


def test_staging_paths_reject_sheet_ids_with_directories(tmp_path: Path) -> None:
    with pytest.raises(StagingError, match="invalid sheet_id"):
        extracted_result_path(tmp_path, "../2009-10")
