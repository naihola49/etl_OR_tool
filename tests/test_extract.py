"""Tests for extract_sheet and the extract output contract."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from pipeline.extract import ExtractError, extract_sheet


def test_extract_parses_typed_fields_and_lineage(write_sheet, make_row) -> None:
    source = write_sheet(
        [
            make_row(
                QUANTITY="3,366.3",
                UNIT_PRICE="3.2",
                ITM_TOT_AM="10,772.16",
            )
        ]
    )

    result = extract_sheet(source, sheet_id="external-001")

    assert result.sheet_id == "external-001"
    assert result.rejects == ()
    assert len(result.records) == 1

    record = result.records[0]
    assert record.sheet_id == "external-001"
    assert record.source_row_number == 2
    assert record.commodity == "20072421013"
    assert record.quantity == Decimal("3366.3")
    assert record.unit_of_measure == "EA"
    assert record.unit_of_measure_desc == "Each"
    assert record.unit_price == Decimal("3.2")
    assert record.item_total_amount == Decimal("10772.16")
    assert record.award_date == date(2009, 10, 20)
    assert record.vendor_code == "AUT8313360"
    assert record.purchase_order == "DO740009102001888"


def test_extract_keeps_lump_sum_rows(write_sheet, make_row) -> None:
    source = write_sheet(
        [
            make_row(
                COMMODITY="2075557",
                QUANTITY="0",
                UNIT_OF_MEASURE="",
                UNIT_OF_MEAS_DESC="",
                UNIT_PRICE="0",
                ITM_TOT_AM="192.57",
            )
        ]
    )

    result = extract_sheet(source, sheet_id="2009-10")

    assert result.rejects == ()
    record = result.records[0]
    assert record.quantity == Decimal("0")
    assert record.unit_price == Decimal("0")
    assert record.unit_of_measure is None
    assert record.unit_of_measure_desc is None
    assert record.item_total_amount == Decimal("192.57")


def test_extract_rejects_unreadable_rows_and_keeps_valid_ones(
    write_sheet, make_row
) -> None:
    source = write_sheet(
        [
            make_row(),
            make_row(
                QUANTITY="",
                UNIT_PRICE="",
                UNIT_OF_MEASURE="",
                ITM_TOT_AM="354.36",
            ),
            make_row(AWARD_DATE="2026-09-09"),
            make_row(UNIT_PRICE="not-a-price"),
        ]
    )

    result = extract_sheet(source, sheet_id="2026-09")

    assert len(result.records) == 1
    assert [reject.reason for reject in result.rejects] == [
        "missing quantity",
        "invalid award_date: 2026-09-09",
        "invalid unit_price: not-a-price",
    ]
    assert [reject.source_row_number for reject in result.rejects] == [3, 4, 5]


def test_extract_requires_sheet_id(write_sheet, make_row) -> None:
    source = write_sheet([make_row()])

    with pytest.raises(ExtractError, match="sheet_id is required"):
        extract_sheet(source, sheet_id="  ")


def test_extract_requires_existing_file(tmp_path: Path) -> None:
    missing = tmp_path / "missing.csv"

    with pytest.raises(ExtractError, match="Sheet not found"):
        extract_sheet(missing, sheet_id="2009-10")


def test_extract_requires_source_columns(write_sheet, make_row) -> None:
    source = write_sheet(
        [make_row()],
        header=["COMMODITY", "QUANTITY", "UNIT_PRICE"],
    )

    with pytest.raises(ExtractError, match="missing required columns"):
        extract_sheet(source, sheet_id="2009-10")
