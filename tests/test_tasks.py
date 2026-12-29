"""Tests for Airflow task wrappers around the pipeline stages."""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

from pipeline.load import list_loaded_sheet_ids, read_loaded_prices
from pipeline.object_store import MemoryObjectStore
from pipeline.selling import read_selling_price
from pipeline.staging import (
    read_extract_result_from_store,
    read_transform_result_from_store,
)
from pipeline.tasks import (
    extract_sheet_to_store,
    list_inbox_sheet_ids,
    load_sheet_from_store,
    score_loaded_sheets,
    transform_sheet_from_store,
)


def _write_template(path: Path, period: str, vendor_price: str) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["commodity", "unit_of_measure", "period", "vendor_price"],
        )
        writer.writeheader()
        writer.writerow(
            {
                "commodity": "20811",
                "unit_of_measure": "EA",
                "period": period,
                "vendor_price": vendor_price,
            }
        )
    return path


def test_list_inbox_sheet_ids_returns_sorted_csv_stems(
    write_sheet, make_row, tmp_path: Path
) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    write_sheet([make_row()], filename="inbox/2009-11.csv")
    write_sheet([make_row()], filename="inbox/2009-10.csv")

    assert list_inbox_sheet_ids(inbox) == ["2009-10", "2009-11"]
    assert list_inbox_sheet_ids(inbox, ["2009-11"]) == ["2009-11"]


def test_orchestrated_tasks_load_and_score_from_warehouse(
    write_sheet, make_row, tmp_path: Path
) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    write_sheet(
        [
            make_row(
                COMMODITY="20811",
                QUANTITY="1",
                UNIT_OF_MEASURE="EA",
                UNIT_OF_MEAS_DESC="Each",
                UNIT_PRICE="10.00",
                ITM_TOT_AM="10.00",
                AWARD_DATE="10/20/2009",
            )
        ],
        filename="inbox/2009-10.csv",
    )
    store = MemoryObjectStore()
    database = tmp_path / "warehouse.duckdb"
    template = _write_template(tmp_path / "template.csv", "2009-10", "10.00")

    extract_sheet_to_store("2009-10", inbox, store)
    transform_sheet_from_store("2009-10", store)
    load_sheet_from_store("2009-10", database, store)
    scored = score_loaded_sheets(["2009-10"], database, template)

    extracted = read_extract_result_from_store(store, "2009-10")
    transformed = read_transform_result_from_store(store, "2009-10")
    loaded = read_loaded_prices(database, "2009-10")
    decision = read_selling_price(database, "2009-10", "20811", "EA")

    assert extracted.records[0].unit_of_measure == "EA"
    assert transformed.prices[0].unit_price == Decimal("10.00")
    assert list_loaded_sheet_ids(database) == ["2009-10"]
    assert loaded[0].unit_price == Decimal("10.00")
    assert scored == 1
    assert decision is not None
    assert decision.vendor_price == Decimal("10.00")
