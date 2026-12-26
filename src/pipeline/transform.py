"""Turn extracted purchase lines into one vendor price per commodity and period.

A sheet is transformed after it is extracted. This function does not read
files and does not write DuckDB.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from decimal import Decimal

from pipeline.schemas import CommodityPrice, ExtractedPurchaseLine, TransformResult


def transform_sheet(
    sheet_id: str,
    records: tuple[ExtractedPurchaseLine, ...],
    commodities: set[str] | None = None,
) -> TransformResult:
    grouped: dict[tuple[str, str, str], list[ExtractedPurchaseLine]] = defaultdict(list)
    excluded_count = 0

    for record in records:
        if commodities is not None and record.commodity not in commodities:
            excluded_count += 1
            continue
        if not _is_priceable(record):
            excluded_count += 1
            continue
        period = record.award_date.strftime("%Y-%m")
        unit = record.unit_of_measure
        if unit is None:
            excluded_count += 1
            continue
        grouped[(period, record.commodity, unit)].append(record)

    prices = [
        _commodity_price(sheet_id, period, commodity, unit, rows)
        for (period, commodity, unit), rows in sorted(grouped.items())
    ]
    return TransformResult(
        sheet_id=sheet_id,
        prices=tuple(prices),
        excluded_count=excluded_count,
    )


def _is_priceable(record: ExtractedPurchaseLine) -> bool:
    return (
        record.quantity > 0
        and record.unit_price > 0
        and record.unit_of_measure is not None
    )


def _commodity_price(
    sheet_id: str,
    period: str,
    commodity: str,
    unit: str,
    rows: list[ExtractedPurchaseLine],
) -> CommodityPrice:
    descriptions = Counter(
        row.unit_of_measure_desc for row in rows if row.unit_of_measure_desc
    )
    description = descriptions.most_common(1)[0][0] if descriptions else None
    return CommodityPrice(
        sheet_id=sheet_id,
        period=period,
        commodity=commodity,
        unit_of_measure=unit,
        unit_of_measure_desc=description,
        observation_count=len(rows),
        unit_price=_median(row.unit_price for row in rows),
    )


def _median(values: Iterable[Decimal]) -> Decimal:
    ordered = sorted(values)
    count = len(ordered)
    middle = count // 2
    if count % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2
