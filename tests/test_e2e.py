"""End-to-end CLI test against two real inbox sheets."""

from __future__ import annotations

import csv
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import duckdb
import pytest

from pipeline.margin import initial_selling_price, next_selling_price
from pipeline.object_store import MinioObjectStore, MinioSettings, minio_available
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


pytest.importorskip("pipeline.cli")
pytestmark = [
    pytest.mark.skipif(
        not _inbox_sheets_available(),
        reason="data/inbox sheets 2009-10 and 2009-11 are required",
    ),
    pytest.mark.skipif(not minio_available(), reason="MinIO is not running"),
]


def _run_cli(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pipeline.cli", *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=env,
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


def test_cli_runs_two_inbox_sheets_through_etl_and_selling_decisions(
    tmp_path: Path,
) -> None:
    testing_dir = tmp_path / "testing"
    database = tmp_path / "warehouse.duckdb"
    template = tmp_path / "top_commodity_prices.csv"
    sheet_args = ["--sheet", SHEETS[0], "--sheet", SHEETS[1]]
    settings = MinioSettings.from_env()
    bucket = f"etl-e2e-{uuid4().hex}"
    env = os.environ.copy()
    env["MINIO_BUCKET"] = bucket
    store = MinioObjectStore(
        MinioSettings(
            endpoint_url=settings.endpoint_url,
            access_key=settings.access_key,
            secret_key=settings.secret_key,
            bucket=bucket,
            region=settings.region,
        )
    )

    extract = _run_cli(
        [
            "extract",
            "--inbox",
            str(INBOX),
            "--out-dir",
            str(testing_dir),
            *sheet_args,
        ],
        env,
    )
    assert extract.returncode == 0, extract.stdout + extract.stderr

    transform = _run_cli(["transform", *sheet_args], env)
    assert transform.returncode == 0, transform.stdout + transform.stderr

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

    load = _run_cli(
        [
            "load",
            "--database",
            str(database),
            *sheet_args,
        ],
        env,
    )
    assert load.returncode == 0, load.stdout + load.stderr

    score = _run_cli(
        [
            "score",
            "--database",
            str(database),
            "--template",
            str(template),
            *sheet_args,
        ],
        env,
    )
    assert score.returncode == 0, score.stdout + score.stderr

    connection = duckdb.connect(str(database), read_only=True)
    try:
        loaded_sheets = [
            row[0]
            for row in connection.execute(
                "SELECT sheet_id FROM sheet_loads ORDER BY sheet_id"
            ).fetchall()
        ]
        assert loaded_sheets == list(SHEETS)

        selling_rows = connection.execute(
            """
            SELECT period, commodity, unit_of_measure
            FROM selling_prices
            ORDER BY period, commodity, unit_of_measure
            """
        ).fetchall()
        assert selling_rows == [
            ("2009-10", COMMODITY, UNIT),
            ("2009-11", COMMODITY, UNIT),
        ]

        for sheet_id in SHEETS:
            extracted = read_extract_result_from_store(store, sheet_id)
            transformed = read_transform_result_from_store(store, sheet_id)
            load_row = connection.execute(
                """
                SELECT price_count, excluded_count
                FROM sheet_loads
                WHERE sheet_id = ?
                """,
                [sheet_id],
            ).fetchone()
            assert load_row is not None
            price_count, excluded_count = load_row
            warehouse_prices = connection.execute(
                """
                SELECT commodity, unit_of_measure, observation_count, unit_price
                FROM commodity_prices
                WHERE sheet_id = ?
                ORDER BY commodity, unit_of_measure
                """,
                [sheet_id],
            ).fetchall()

            assert extracted.sheet_id == sheet_id
            assert extracted.records
            assert transformed.sheet_id == sheet_id
            assert transformed.prices
            assert price_count == len(transformed.prices)
            assert excluded_count == transformed.excluded_count
            assert len(warehouse_prices) == len(transformed.prices)
            expected_prices = sorted(
                transformed.prices,
                key=lambda price: (price.commodity, price.unit_of_measure),
            )
            assert [
                (commodity, unit, observation_count, Decimal(str(unit_price)))
                for commodity, unit, observation_count, unit_price in warehouse_prices
            ] == [
                (
                    price.commodity,
                    price.unit_of_measure,
                    price.observation_count,
                    price.unit_price,
                )
                for price in expected_prices
            ]
    finally:
        connection.close()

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

    assert october.previous_vendor_price is None
    assert october.vendor_price == october_vendor_price
    assert abs(october.selling_price - expected_october_selling_price) < Decimal(
        "0.000001"
    )
    assert november.previous_vendor_price == october.vendor_price
    assert abs(november.previous_selling_price - october.selling_price) < Decimal(
        "0.000001"
    )
    assert november.vendor_price == november_vendor_price
    assert abs(november.selling_price - expected_november_selling_price) < Decimal(
        "0.000001"
    )
