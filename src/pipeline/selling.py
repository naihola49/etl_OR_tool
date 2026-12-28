"""Persist finalized selling prices and score one period at a time.

The first time a commodity and unit appear, selling price is initialized
from the price template. After that period is stored, later periods roll
forward the last persisted selling price and vendor price.
"""

from __future__ import annotations

import csv
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path

import duckdb

from pipeline.margin import (
    DEFAULT_MIN_MARGIN,
    DEFAULT_STARTING_MARGIN,
    MarginError,
    MarginPeriod,
    initial_selling_price,
    margin,
    next_selling_price,
)
from pipeline.schemas import CommodityPrice


def score_period(
    database: str | Path,
    period: str,
    prices: Sequence[CommodityPrice],
    template_path: str | Path,
    starting_margin: Decimal = DEFAULT_STARTING_MARGIN,
    min_margin: Decimal = DEFAULT_MIN_MARGIN,
) -> tuple[MarginPeriod, ...]:
    if not period.strip():
        raise MarginError("period is required")

    template_prices = read_template_prices(template_path)
    database_path = Path(database)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    scored: list[MarginPeriod] = []

    connection = duckdb.connect(str(database_path))
    try:
        _ensure_schema(connection)
        connection.execute("BEGIN")
        for price in prices:
            if price.period != period:
                raise MarginError(
                    f"price period {price.period} does not match {period}"
                )
            decision = _score_price(
                connection,
                price,
                template_prices,
                starting_margin=starting_margin,
                min_margin=min_margin,
            )
            _replace_selling_price(connection, decision)
            scored.append(decision)
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()

    return tuple(scored)


def read_selling_price(
    database: str | Path,
    period: str,
    commodity: str,
    unit_of_measure: str,
) -> MarginPeriod | None:
    connection = duckdb.connect(str(database), read_only=True)
    try:
        row = connection.execute(
            """
            SELECT period, commodity, unit_of_measure, vendor_price,
                   previous_vendor_price, previous_selling_price, selling_price,
                   previous_margin, current_margin, price_changed, unprofitable
            FROM selling_prices
            WHERE period = ? AND commodity = ? AND unit_of_measure = ?
            """,
            [period, commodity, unit_of_measure],
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        return None
    return _row_to_period(row)


def read_template_prices(
    template_path: str | Path,
) -> dict[tuple[str, str, str], Decimal]:
    path = Path(template_path)
    if not path.is_file():
        raise MarginError(f"Price template not found: {path}")

    prices: dict[tuple[str, str, str], Decimal] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"commodity", "unit_of_measure", "period", "vendor_price"}
        if reader.fieldnames is None or not required.issubset(reader.fieldnames):
            raise MarginError(f"{path} is missing template price columns")
        for row in reader:
            key = (row["commodity"], row["unit_of_measure"], row["period"])
            try:
                prices[key] = Decimal(row["vendor_price"])
            except (InvalidOperation, KeyError) as exc:
                raise MarginError(f"{path} has an invalid vendor_price") from exc
    return prices


def _score_price(
    connection: duckdb.DuckDBPyConnection,
    price: CommodityPrice,
    template_prices: dict[tuple[str, str, str], Decimal],
    starting_margin: Decimal,
    min_margin: Decimal,
) -> MarginPeriod:
    previous = _latest_prior_selling_price(
        connection,
        commodity=price.commodity,
        unit_of_measure=price.unit_of_measure,
        period=price.period,
    )
    if previous is None:
        vendor_price = _template_vendor_price(template_prices, price)
        selling_price = initial_selling_price(vendor_price, starting_margin)
        return MarginPeriod(
            period=price.period,
            commodity=price.commodity,
            unit_of_measure=price.unit_of_measure,
            vendor_price=vendor_price,
            previous_vendor_price=None,
            previous_selling_price=selling_price,
            selling_price=selling_price,
            previous_margin=None,
            current_margin=margin(selling_price, vendor_price),
            price_changed=False,
            unprofitable=False,
        )

    (
        selling_price,
        previous_margin,
        current_margin,
        price_changed,
        unprofitable,
    ) = next_selling_price(
        previous.selling_price,
        previous.vendor_price,
        price.unit_price,
        min_margin=min_margin,
    )
    return MarginPeriod(
        period=price.period,
        commodity=price.commodity,
        unit_of_measure=price.unit_of_measure,
        vendor_price=price.unit_price,
        previous_vendor_price=previous.vendor_price,
        previous_selling_price=previous.selling_price,
        selling_price=selling_price,
        previous_margin=previous_margin,
        current_margin=current_margin,
        price_changed=price_changed,
        unprofitable=unprofitable,
    )


def _template_vendor_price(
    template_prices: dict[tuple[str, str, str], Decimal],
    price: CommodityPrice,
) -> Decimal:
    key = (price.commodity, price.unit_of_measure, price.period)
    vendor_price = template_prices.get(key)
    if vendor_price is None:
        raise MarginError(
            "template has no vendor price for "
            f"{price.commodity} {price.unit_of_measure} {price.period}"
        )
    return vendor_price


def _latest_prior_selling_price(
    connection: duckdb.DuckDBPyConnection,
    commodity: str,
    unit_of_measure: str,
    period: str,
) -> MarginPeriod | None:
    row = connection.execute(
        """
        SELECT period, commodity, unit_of_measure, vendor_price,
               previous_vendor_price, previous_selling_price, selling_price,
               previous_margin, current_margin, price_changed, unprofitable
        FROM selling_prices
        WHERE commodity = ? AND unit_of_measure = ? AND period < ?
        ORDER BY period DESC
        LIMIT 1
        """,
        [commodity, unit_of_measure, period],
    ).fetchone()
    if row is None:
        return None
    return _row_to_period(row)


def _replace_selling_price(
    connection: duckdb.DuckDBPyConnection,
    decision: MarginPeriod,
) -> None:
    connection.execute(
        """
        DELETE FROM selling_prices
        WHERE period = ? AND commodity = ? AND unit_of_measure = ?
        """,
        [decision.period, decision.commodity, decision.unit_of_measure],
    )
    connection.execute(
        """
        INSERT INTO selling_prices (
            period, commodity, unit_of_measure, vendor_price,
            previous_vendor_price, previous_selling_price, selling_price,
            previous_margin, current_margin, price_changed, unprofitable,
            initialized
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            decision.period,
            decision.commodity,
            decision.unit_of_measure,
            decision.vendor_price,
            decision.previous_vendor_price,
            decision.previous_selling_price,
            decision.selling_price,
            decision.previous_margin,
            decision.current_margin,
            decision.price_changed,
            decision.unprofitable,
            decision.previous_vendor_price is None,
        ],
    )


def _ensure_schema(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS selling_prices (
            period VARCHAR NOT NULL,
            commodity VARCHAR NOT NULL,
            unit_of_measure VARCHAR NOT NULL,
            vendor_price DECIMAL(18, 6) NOT NULL,
            previous_vendor_price DECIMAL(18, 6),
            previous_selling_price DECIMAL(18, 6) NOT NULL,
            selling_price DECIMAL(18, 6) NOT NULL,
            previous_margin DECIMAL(18, 6),
            current_margin DECIMAL(18, 6),
            price_changed BOOLEAN NOT NULL,
            unprofitable BOOLEAN NOT NULL,
            initialized BOOLEAN NOT NULL,
            PRIMARY KEY (period, commodity, unit_of_measure)
        )
        """
    )


def _row_to_period(row: tuple[object, ...]) -> MarginPeriod:
    return MarginPeriod(
        period=str(row[0]),
        commodity=str(row[1]),
        unit_of_measure=str(row[2]),
        vendor_price=_as_decimal(row[3]),
        previous_vendor_price=(None if row[4] is None else _as_decimal(row[4])),
        previous_selling_price=_as_decimal(row[5]),
        selling_price=_as_decimal(row[6]),
        previous_margin=None if row[7] is None else _as_decimal(row[7]),
        current_margin=None if row[8] is None else _as_decimal(row[8]),
        price_changed=bool(row[9]),
        unprofitable=bool(row[10]),
    )


def _as_decimal(value: object) -> Decimal:
    return Decimal(str(value))
