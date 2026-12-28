"""End-to-end CLI test against two real inbox sheets."""

from __future__ import annotations

import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from pipeline.staging import (
    extracted_result_path,
    read_extract_result,
    read_transform_result,
    transformed_result_path,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
INBOX = REPO_ROOT / "data" / "inbox"
SHEETS = ("2009-10", "2009-11")


def _inbox_sheets_available() -> bool:
    return all((INBOX / f"{sheet_id}.csv").is_file() for sheet_id in SHEETS)


pytest.importorskip("pipeline.cli")
pytestmark = pytest.mark.skipif(
    not _inbox_sheets_available(),
    reason="data/inbox sheets 2009-10 and 2009-11 are required",
)


def test_cli_runs_two_inbox_sheets_through_extract_transform_and_load(
    tmp_path: Path,
) -> None:
    staging_dir = tmp_path / "staging"
    testing_dir = tmp_path / "testing"
    database = tmp_path / "warehouse.duckdb"

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pipeline.cli",
            "run",
            "--inbox",
            str(INBOX),
            "--out-dir",
            str(testing_dir),
            "--staging-dir",
            str(staging_dir),
            "--database",
            str(database),
            "--sheet",
            SHEETS[0],
            "--sheet",
            SHEETS[1],
        ],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr

    connection = duckdb.connect(str(database), read_only=True)
    try:
        loaded_sheets = [
            row[0]
            for row in connection.execute(
                "SELECT sheet_id FROM sheet_loads ORDER BY sheet_id"
            ).fetchall()
        ]
        assert loaded_sheets == list(SHEETS)

        for sheet_id in SHEETS:
            extracted = read_extract_result(
                extracted_result_path(staging_dir, sheet_id)
            )
            transformed = read_transform_result(
                transformed_result_path(staging_dir, sheet_id)
            )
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
