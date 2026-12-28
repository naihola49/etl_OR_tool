"""Turn extracted purchase lines into one vendor price per commodity and period.

A sheet is transformed after it is extracted. Priceable rows are converted
onto the commodity's standard unit when a conversion exists. This function
does not read files and does not write DuckDB.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from decimal import Decimal

from pipeline.schemas import CommodityPrice, ExtractedPurchaseLine, TransformResult

# factor_to_standard: standard_unit_price = unit_price / factor
UNIT_CONVERSIONS: dict[str, tuple[str, Decimal, str]] = {
    "EA": ("EA", Decimal("1"), "Each"),
    "UNIT": ("EA", Decimal("1"), "Each"),
    "PK": ("EA", Decimal("10"), "Each"),
    "PKG": ("EA", Decimal("10"), "Each"),
    "BOX": ("EA", Decimal("12"), "Each"),
    "CASE": ("EA", Decimal("24"), "Each"),
    "BTL": ("EA", Decimal("1"), "Each"),
    "KIT": ("EA", Decimal("1"), "Each"),
    "RL": ("FT", Decimal("100"), "Foot"),
    "FT": ("FT", Decimal("1"), "Foot"),
    "LB": ("TON", Decimal("0.0005"), "Ton"),
    "TON": ("TON", Decimal("1"), "Ton"),
    "SACK": ("TON", Decimal("0.047"), "Ton"),
    "CUYD": ("CUYD", Decimal("1"), "Cubic Yard"),
    "YD": ("CUYD", Decimal("1"), "Cubic Yard"),
    "GAL": ("GAL", Decimal("1"), "Gallon"),
    "CYL": ("CYL", Decimal("1"), "Cylinder"),
    "DEWR": ("DEWR", Decimal("1"), "Dewar"),
    "LOT": ("LOT", Decimal("1"), "Lot"),
    "DOL": ("DOL", Decimal("1"), "Dollar"),
}

COMMODITY_STANDARD_UNITS: dict[str, str] = {
    "54523": "EA",
    "20811": "EA",
    "75077": "TON",
    "75052": "TON",
    "72582": "EA",
    "47599": "EA",
    "7451413": "TON",
    "34072": "EA",
    "4759903": "EA",
    "20454": "EA",
    "20710": "EA",
    "28586": "EA",
    "17513": "EA",
    "20092": "EA",
    "43042": "CYL",
    "8857848": "TON",
    "20464": "EA",
}


def transform_sheet(
    sheet_id: str,
    records: tuple[ExtractedPurchaseLine, ...],
    commodities: set[str] | None = None,
) -> TransformResult:
    grouped: dict[tuple[str, str, str], list[tuple[ExtractedPurchaseLine, Decimal]]] = (
        defaultdict(list)
    )
    excluded_count = 0

    for record in records:
        if commodities is not None and record.commodity not in commodities:
            excluded_count += 1
            continue
        if not _is_priceable(record):
            excluded_count += 1
            continue
        period = record.award_date.strftime("%Y-%m")
        unit, unit_price = _standardized_price(record)
        grouped[(period, record.commodity, unit)].append((record, unit_price))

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


def _standardized_price(record: ExtractedPurchaseLine) -> tuple[str, Decimal]:
    unit = record.unit_of_measure
    if unit is None:
        raise ValueError("unit_of_measure is required for a priceable row")

    conversion = UNIT_CONVERSIONS.get(unit)
    standard_unit = COMMODITY_STANDARD_UNITS.get(record.commodity)
    if conversion is None:
        return unit, record.unit_price

    converted_unit, factor, _description = conversion
    converted_price = record.unit_price / factor
    if standard_unit is None:
        return unit, record.unit_price
    if converted_unit == standard_unit or unit in {"YD", "RL"}:
        return converted_unit, converted_price
    return unit, record.unit_price


def _commodity_price(
    sheet_id: str,
    period: str,
    commodity: str,
    unit: str,
    rows: list[tuple[ExtractedPurchaseLine, Decimal]],
) -> CommodityPrice:
    conversion = UNIT_CONVERSIONS.get(unit)
    if conversion is not None and conversion[0] == unit:
        description = conversion[2]
    else:
        descriptions = Counter(
            record.unit_of_measure_desc
            for record, _price in rows
            if record.unit_of_measure_desc
        )
        description = descriptions.most_common(1)[0][0] if descriptions else None
    return CommodityPrice(
        sheet_id=sheet_id,
        period=period,
        commodity=commodity,
        unit_of_measure=unit,
        unit_of_measure_desc=description,
        observation_count=len(rows),
        unit_price=_median(price for _record, price in rows),
    )


def _median(values: Iterable[Decimal]) -> Decimal:
    ordered = sorted(values)
    count = len(ordered)
    middle = count // 2
    if count % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2
