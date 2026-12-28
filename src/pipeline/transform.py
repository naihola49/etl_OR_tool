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

# CONVERSION_NOTES = """
# Unit conversions run in transform so each top commodity can be priced on one
# standard unit. Extract keeps the source quantity, unit, and price.
# Standard factors use common US measures: 1 EA = 1 EA, 1 LB = 0.0005 TON,
# 1 TON = 1 TON, 1 FT = 1 FT, 1 CUYD = 1 CUYD, 1 GAL = 1 GAL, 1 CYL = 1 CYL.
#
# Fabricated pack factors, chosen only for this dataset and ETL ease:
# UNIT->EA 1, PK/PKG->EA 10, BOX->EA 12, CASE->EA 24, BTL/KIT->EA 1,
# RL->FT 100, SACK->TON 0.047, YD->CUYD 1.
#
# Leftover units that still would not match the commodity standard unit
# also use placeholder factors, flagged on the transformed price:
# DOL->standard 1, LOT->standard 1, GAL->EA 1, FT->EA 0.1, RL->EA 10,
# CUYD/YD->TON 1.4, EA/UNIT->TON 0.025, LOT->TON 1, DEWR/EA/DOL->CYL 1,
# TON->CYL 20.
#
# These estimates keep local ETL grouping simple. In a real production
# environment I would confirm every fabricated factor with the business team.
# """

# factor_to_standard: standard_unit_price = unit_price / factor
# fabricated factors are flagged on the transformed price.
UNIT_CONVERSIONS: dict[str, tuple[str, Decimal, str, bool]] = {
    "EA": ("EA", Decimal("1"), "Each", False),
    "UNIT": ("EA", Decimal("1"), "Each", True),
    "PK": ("EA", Decimal("10"), "Each", True),
    "PKG": ("EA", Decimal("10"), "Each", True),
    "BOX": ("EA", Decimal("12"), "Each", True),
    "CASE": ("EA", Decimal("24"), "Each", True),
    "BTL": ("EA", Decimal("1"), "Each", True),
    "KIT": ("EA", Decimal("1"), "Each", True),
    "RL": ("FT", Decimal("100"), "Foot", True),
    "FT": ("FT", Decimal("1"), "Foot", False),
    "LB": ("TON", Decimal("0.0005"), "Ton", False),
    "TON": ("TON", Decimal("1"), "Ton", False),
    "SACK": ("TON", Decimal("0.047"), "Ton", True),
    "CUYD": ("CUYD", Decimal("1"), "Cubic Yard", False),
    "YD": ("CUYD", Decimal("1"), "Cubic Yard", True),
    "GAL": ("GAL", Decimal("1"), "Gallon", False),
    "CYL": ("CYL", Decimal("1"), "Cylinder", False),
    "DEWR": ("DEWR", Decimal("1"), "Dewar", False),
    "LOT": ("LOT", Decimal("1"), "Lot", False),
    "DOL": ("DOL", Decimal("1"), "Dollar", False),
}

COMMODITY_STANDARD_UNITS: dict[str, tuple[str, str]] = {
    "54523": ("EA", "Each"),
    "20811": ("EA", "Each"),
    "75077": ("TON", "Ton"),
    "75052": ("TON", "Ton"),
    "72582": ("EA", "Each"),
    "47599": ("EA", "Each"),
    "7451413": ("TON", "Ton"),
    "34072": ("EA", "Each"),
    "4759903": ("EA", "Each"),
    "20454": ("EA", "Each"),
    "20710": ("EA", "Each"),
    "28586": ("EA", "Each"),
    "17513": ("EA", "Each"),
    "20092": ("EA", "Each"),
    "43042": ("CYL", "Cylinder"),
    "8857848": ("TON", "Ton"),
    "20464": ("EA", "Each"),
}

# Leftover source or intermediate units that still miss the commodity
# standard. Every leftover factor is fabricated and flagged.
LEFTOVER_CONVERSIONS: dict[tuple[str, str], tuple[Decimal, bool]] = {
    ("EA", "DOL"): (Decimal("1"), True),
    ("EA", "LOT"): (Decimal("1"), True),
    ("EA", "GAL"): (Decimal("1"), True),
    ("EA", "FT"): (Decimal("0.1"), True),
    ("TON", "CUYD"): (Decimal("1.4"), True),
    ("TON", "EA"): (Decimal("0.025"), True),
    ("TON", "UNIT"): (Decimal("0.025"), True),
    ("TON", "LOT"): (Decimal("1"), True),
    ("TON", "DOL"): (Decimal("1"), True),
    ("CYL", "DEWR"): (Decimal("1"), True),
    ("CYL", "EA"): (Decimal("1"), True),
    ("CYL", "DOL"): (Decimal("1"), True),
    ("CYL", "TON"): (Decimal("20"), True),
}


def transform_sheet(
    sheet_id: str,
    records: tuple[ExtractedPurchaseLine, ...],
    commodities: set[str] | None = None,
) -> TransformResult:
    grouped: dict[
        tuple[str, str, str], list[tuple[ExtractedPurchaseLine, Decimal, bool]]
    ] = defaultdict(list)
    excluded_count = 0

    for record in records:
        if commodities is not None and record.commodity not in commodities:
            excluded_count += 1
            continue
        if not _is_priceable(record):
            excluded_count += 1
            continue
        period = record.award_date.strftime("%Y-%m")
        unit, unit_price, flagged = _standardized_price(record)
        grouped[(period, record.commodity, unit)].append((record, unit_price, flagged))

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


def _standardized_price(
    record: ExtractedPurchaseLine,
) -> tuple[str, Decimal, bool]:
    unit = record.unit_of_measure
    if unit is None:
        raise ValueError("unit_of_measure is required for a priceable row")

    standard = COMMODITY_STANDARD_UNITS.get(record.commodity)
    if standard is None:
        return unit, record.unit_price, False

    standard_unit, _standard_desc = standard
    converted_unit, factor, flagged = _conversion_for(unit, standard_unit)
    if converted_unit is None or factor is None:
        return unit, record.unit_price, False
    return converted_unit, record.unit_price / factor, flagged


def _conversion_for(
    unit: str, standard_unit: str
) -> tuple[str | None, Decimal | None, bool]:
    conversion = UNIT_CONVERSIONS.get(unit)
    if conversion is None:
        leftover = LEFTOVER_CONVERSIONS.get((standard_unit, unit))
        if leftover is None:
            return None, None, False
        factor, flagged = leftover
        return standard_unit, factor, flagged

    converted_unit, factor, _description, flagged = conversion
    if converted_unit == standard_unit:
        return converted_unit, factor, flagged

    leftover = LEFTOVER_CONVERSIONS.get((standard_unit, converted_unit))
    if leftover is None:
        leftover = LEFTOVER_CONVERSIONS.get((standard_unit, unit))
    if leftover is None:
        return converted_unit, factor, flagged

    leftover_factor, leftover_flagged = leftover
    return standard_unit, factor * leftover_factor, flagged or leftover_flagged


def _commodity_price(
    sheet_id: str,
    period: str,
    commodity: str,
    unit: str,
    rows: list[tuple[ExtractedPurchaseLine, Decimal, bool]],
) -> CommodityPrice:
    standard = COMMODITY_STANDARD_UNITS.get(commodity)
    if standard is not None and standard[0] == unit:
        description = standard[1]
    else:
        descriptions = Counter(
            record.unit_of_measure_desc
            for record, _price, _flagged in rows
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
        unit_price=_median(price for _record, price, _flagged in rows),
        conversion_flagged=any(flagged for _record, _price, flagged in rows),
    )


def _median(values: Iterable[Decimal]) -> Decimal:
    ordered = sorted(values)
    count = len(ordered)
    middle = count // 2
    if count % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2
