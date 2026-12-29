"""Airflow-callable pipeline tasks.

Each task takes explicit sheet ids and reads paths from the environment so
workers can run extract and transform in parallel. Load writes DuckDB one
sheet at a time. Score reads loaded warehouse prices and runs periods in
order.
"""

from __future__ import annotations

import os
from pathlib import Path

from pipeline.extract import ExtractError, extract_sheet
from pipeline.load import list_loaded_sheet_ids, load_sheet, read_loaded_prices
from pipeline.object_store import MinioObjectStore, ObjectStore
from pipeline.selling import read_template_prices, score_period
from pipeline.staging import (
    read_extract_result_from_store,
    read_transform_result_from_store,
    write_extract_result_to_store,
    write_transform_result_to_store,
)
from pipeline.transform import transform_sheet

DEFAULT_INBOX = Path("data/inbox")
DEFAULT_DATABASE = Path("data/warehouse.duckdb")
DEFAULT_TEMPLATE = Path("data/testing/top_commodity_prices.csv")


def inbox_dir() -> Path:
    return Path(os.environ.get("PIPELINE_INBOX", DEFAULT_INBOX))


def database_path() -> Path:
    return Path(os.environ.get("PIPELINE_DATABASE", DEFAULT_DATABASE))


def template_path() -> Path:
    return Path(os.environ.get("PIPELINE_TEMPLATE", DEFAULT_TEMPLATE))


def list_inbox_sheet_ids(
    inbox: Path | None = None,
    sheet_ids: list[str] | None = None,
) -> list[str]:
    inbox_path = inbox or inbox_dir()
    if not inbox_path.is_dir():
        raise ExtractError(f"Inbox not found: {inbox_path}")

    if sheet_ids:
        selected = []
        for sheet_id in sheet_ids:
            sheet_path = inbox_path / f"{sheet_id}.csv"
            if not sheet_path.is_file():
                raise ExtractError(f"Sheet not found: {sheet_path}")
            selected.append(sheet_id)
        return selected

    found = sorted(path.stem for path in inbox_path.glob("*.csv"))
    if not found:
        raise ExtractError(f"No CSV sheets found in {inbox_path}")
    return found


def extract_sheet_to_store(
    sheet_id: str,
    inbox: Path | None = None,
    store: ObjectStore | None = None,
) -> str:
    inbox_path = inbox or inbox_dir()
    sheet_path = inbox_path / f"{sheet_id}.csv"
    result = extract_sheet(sheet_path, sheet_id=sheet_id)
    write_extract_result_to_store(store or MinioObjectStore(), result)
    return sheet_id


def transform_sheet_from_store(
    sheet_id: str,
    store: ObjectStore | None = None,
) -> str:
    object_store = store or MinioObjectStore()
    extracted = read_extract_result_from_store(object_store, sheet_id)
    transformed = transform_sheet(extracted.sheet_id, extracted.records)
    write_transform_result_to_store(object_store, transformed)
    return sheet_id


def load_sheet_from_store(
    sheet_id: str,
    database: Path | None = None,
    store: ObjectStore | None = None,
) -> str:
    object_store = store or MinioObjectStore()
    transformed = read_transform_result_from_store(object_store, sheet_id)
    load_sheet(database or database_path(), transformed)
    return sheet_id


def score_loaded_sheets(
    sheet_ids: list[str] | None = None,
    database: Path | None = None,
    template: Path | None = None,
) -> int:
    warehouse = database or database_path()
    prices_template = template or template_path()
    selected = sorted(sheet_ids or list_loaded_sheet_ids(warehouse))
    if not selected:
        raise ExtractError("No loaded sheets available to score")

    template_prices = read_template_prices(prices_template)
    total_decisions = 0
    for sheet_id in selected:
        loaded_prices = read_loaded_prices(warehouse, sheet_id)
        period_keys = {
            (commodity, unit)
            for commodity, unit, period in template_prices
            if period == sheet_id
        }
        prices = [
            price
            for price in loaded_prices
            if (price.commodity, price.unit_of_measure) in period_keys
        ]
        scored = score_period(warehouse, sheet_id, prices, prices_template)
        total_decisions += len(scored)
    return total_decisions
