"""End-to-end pipeline test using in-memory object storage."""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from pipeline.cli import extract_inbox, load_staging, score_staging, transform_staging
from pipeline.margin import initial_selling_price, next_selling_price
from pipeline.object_store import MemoryObjectStore
from pipeline.selling import read_selling_price
from pipeline.staging import (
    read_extract_result_from_store,
    read_transform_result_from_store,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
INBOX = REPO_ROOT / "data" / "inbox"
SHEETS = ("2009-10", "2009-11")
COMMODITY = "20811"
UNIT = "EA"


def _inbox_sheets_available() -> bool:
    return all((INBOX / f"{sheet_id}.csv").is_file() for sheet_id in SHEETS)


pytestmark = pytest.mark.skipif(
    not _inbox_sheets_available(),
    reason="data/inbox sheets 2009-10 and 2009-11 are required",
)


def _write_template(path: Path, rows: list[tuple[str, str]]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["commodity", "unit_of_measure", "period", "vendor_price"],
        )
        writer.writeheader()
        for period, vendor_price in rows:
            writer.writerow(
                {
                    "commodity": COMMODITY,
                    "unit_of_measure": UNIT,
                    "period": period,
                    "vendor_price": vendor_price,
                }
            )
    return path


def test_pipeline_runs_two_inbox_sheets_through_object_storage(
    tmp_path: Path,
) -> None:
    store = MemoryObjectStore()
    testing_dir = tmp_path / "testing"
    database = tmp_path / "warehouse.duckdb"
    template = tmp_path / "top_commodity_prices.csv"
    sheet_ids = list(SHEETS)

    extract_status = extract_inbox(INBOX, sheet_ids, testing_dir, store)
    assert extract_status == 0
    transform_staging(sheet_ids, store)

    template_rows: list[tuple[str, str]] = []
    monthly_vendor_prices: dict[str, Decimal] = {}
    for sheet_id in SHEETS:
        transformed = read_transform_result_from_store(store, sheet_id)
        match = [
            price
            for price in transformed.prices
            if price.commodity == COMMODITY and price.unit_of_measure == UNIT
        ]
        assert len(match) == 1
        monthly_vendor_prices[sheet_id] = match[0].unit_price
        template_rows.append((sheet_id, str(match[0].unit_price)))
    _write_template(template, template_rows)

    load_staging(database, sheet_ids, store)
    score_staging(database, template, sheet_ids, store)

    connection = duckdb.connect(str(database), read_only=True)
    try:
        loaded_sheets = [
            row[0]
            for row in connection.execute(
                "SELECT sheet_id FROM sheet_loads ORDER BY sheet_id"
            ).fetchall()
        ]
        assert loaded_sheets == list(SHEETS)
    finally:
        connection.close()

    for sheet_id in SHEETS:
        extracted = read_extract_result_from_store(store, sheet_id)
        transformed = read_transform_result_from_store(store, sheet_id)
        assert extracted.sheet_id == sheet_id
        assert extracted.records
        assert transformed.prices

    october = read_selling_price(database, "2009-10", COMMODITY, UNIT)
    november = read_selling_price(database, "2009-11", COMMODITY, UNIT)
    assert october is not None
    assert november is not None

    october_vendor_price = monthly_vendor_prices["2009-10"]
    november_vendor_price = monthly_vendor_prices["2009-11"]
    expected_october_selling_price = initial_selling_price(october_vendor_price)
    (
        expected_november_selling_price,
        _previous_margin,
        _current_margin,
        _price_changed,
        _unprofitable,
    ) = next_selling_price(
        expected_october_selling_price,
        october_vendor_price,
        november_vendor_price,
    )

    assert october.vendor_price == october_vendor_price
    assert abs(october.selling_price - expected_october_selling_price) < Decimal(
        "0.000001"
    )
    assert november.previous_vendor_price == october.vendor_price
    assert november.vendor_price == november_vendor_price
    assert abs(november.selling_price - expected_november_selling_price) < Decimal(
        "0.000001"
    )
