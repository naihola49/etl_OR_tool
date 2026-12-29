"""Load one transformed sheet into DuckDB.

The caller passes a database path and a TransformResult, or the JSON file
that holds that result. Load replaces the sheet's existing prices in one
transaction so a retry does not duplicate rows.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import duckdb

from pipeline.schemas import CommodityPrice, TransformResult
from pipeline.staging import read_transform_result


class LoadError(ValueError):
    """Raised when a transformed sheet cannot be loaded."""


def load_sheet(database: str | Path, result: TransformResult) -> None:
    _validate_result(result)
    database_path = Path(database)
    database_path.parent.mkdir(parents=True, exist_ok=True)

    connection = duckdb.connect(str(database_path))
    try:
        _ensure_schema(connection)
        connection.execute("BEGIN")
        connection.execute(
            "DELETE FROM commodity_prices WHERE sheet_id = ?",
            [result.sheet_id],
        )
        connection.execute(
            "DELETE FROM sheet_loads WHERE sheet_id = ?",
            [result.sheet_id],
        )
        if result.prices:
            connection.executemany(
                """
                INSERT INTO commodity_prices (
                    sheet_id, period, commodity, unit_of_measure,
                    unit_of_measure_desc, observation_count, unit_price,
                    conversion_flagged
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [_price_row(price) for price in result.prices],
            )
        connection.execute(
            """
            INSERT INTO sheet_loads (
                sheet_id, excluded_count, price_count, loaded_at
            ) VALUES (?, ?, ?, ?)
            """,
            [
                result.sheet_id,
                result.excluded_count,
                len(result.prices),
                datetime.now(UTC),
            ],
        )
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def load_transformed_sheet(database: str | Path, source: str | Path) -> TransformResult:
    result = read_transform_result(source)
    load_sheet(database, result)
    return result


def list_loaded_sheet_ids(database: str | Path) -> list[str]:
    database_path = Path(database)
    if not database_path.is_file():
        return []

    connection = duckdb.connect(str(database_path), read_only=True)
    try:
        rows = connection.execute(
            "SELECT sheet_id FROM sheet_loads ORDER BY sheet_id"
        ).fetchall()
    finally:
        connection.close()
    return [str(sheet_id) for (sheet_id,) in rows]


def read_loaded_prices(
    database: str | Path, sheet_id: str
) -> tuple[CommodityPrice, ...]:
    database_path = Path(database)
    if not database_path.is_file():
        raise LoadError(f"Warehouse not found: {database_path}")

    connection = duckdb.connect(str(database_path), read_only=True)
    try:
        rows = connection.execute(
            """
            SELECT sheet_id, period, commodity, unit_of_measure,
                   unit_of_measure_desc, observation_count, unit_price,
                   conversion_flagged
            FROM commodity_prices
            WHERE sheet_id = ?
            ORDER BY period, commodity, unit_of_measure
            """,
            [sheet_id],
        ).fetchall()
    finally:
        connection.close()

    return tuple(
        CommodityPrice(
            sheet_id=str(row_sheet_id),
            period=str(period),
            commodity=str(commodity),
            unit_of_measure=str(unit_of_measure),
            unit_of_measure_desc=(
                None if unit_of_measure_desc is None else str(unit_of_measure_desc)
            ),
            observation_count=int(observation_count),
            unit_price=Decimal(str(unit_price)),
            conversion_flagged=bool(conversion_flagged),
        )
        for (
            row_sheet_id,
            period,
            commodity,
            unit_of_measure,
            unit_of_measure_desc,
            observation_count,
            unit_price,
            conversion_flagged,
        ) in rows
    )


def _validate_result(result: TransformResult) -> None:
    if not result.sheet_id.strip():
        raise LoadError("sheet_id is required")
    mismatched = [
        price.sheet_id for price in result.prices if price.sheet_id != result.sheet_id
    ]
    if mismatched:
        raise LoadError(
            f"price sheet_id {mismatched[0]} does not match {result.sheet_id}"
        )


def _ensure_schema(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS commodity_prices (
            sheet_id VARCHAR NOT NULL,
            period VARCHAR NOT NULL,
            commodity VARCHAR NOT NULL,
            unit_of_measure VARCHAR NOT NULL,
            unit_of_measure_desc VARCHAR,
            observation_count INTEGER NOT NULL,
            unit_price DECIMAL(18, 6) NOT NULL,
            conversion_flagged BOOLEAN NOT NULL,
            PRIMARY KEY (sheet_id, period, commodity, unit_of_measure)
        )
        """
    )
    _ensure_conversion_flagged_column(connection)
    _ensure_unit_price_decimal(connection)
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS sheet_loads (
            sheet_id VARCHAR PRIMARY KEY,
            excluded_count INTEGER NOT NULL,
            price_count INTEGER NOT NULL,
            loaded_at TIMESTAMP NOT NULL
        )
        """
    )


def _price_row(price: CommodityPrice) -> tuple[object, ...]:
    return (
        price.sheet_id,
        price.period,
        price.commodity,
        price.unit_of_measure,
        price.unit_of_measure_desc,
        price.observation_count,
        price.unit_price,
        price.conversion_flagged,
    )


def _ensure_unit_price_decimal(connection: duckdb.DuckDBPyConnection) -> None:
    row = connection.execute(
        """
        SELECT data_type
        FROM information_schema.columns
        WHERE table_name = 'commodity_prices' AND column_name = 'unit_price'
        """
    ).fetchone()
    if row is not None and not str(row[0]).upper().startswith("DECIMAL"):
        connection.execute(
            """
            ALTER TABLE commodity_prices
            ALTER COLUMN unit_price TYPE DECIMAL(18, 6)
            """
        )


def _ensure_conversion_flagged_column(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    columns = {
        str(row[0])
        for row in connection.execute("DESCRIBE commodity_prices").fetchall()
    }
    if "conversion_flagged" not in columns:
        connection.execute(
            """
            ALTER TABLE commodity_prices
            ADD COLUMN conversion_flagged BOOLEAN DEFAULT FALSE
            """
        )
