"""Extract one purchase sheet into the transform input contract.

Callers pass a CSV path and a sheet id. Extract keeps the source quantity,
unit, and price. Unit conversion and price logic belong later.
"""

from __future__ import annotations

import csv
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pipeline.schemas import (
    SOURCE_COLUMNS,
    ExtractedPurchaseLine,
    ExtractReject,
    ExtractResult,
)

DATE_FORMAT = "%m/%d/%Y"


class ExtractError(ValueError):
    """Raised when a sheet cannot be extracted at all."""


def extract_sheet(source: str | Path, sheet_id: str) -> ExtractResult:
    if not sheet_id.strip():
        raise ExtractError("sheet_id is required")

    source_path = Path(source)
    if not source_path.is_file():
        raise ExtractError(f"Sheet not found: {source_path}")

    extracted_at = datetime.now(UTC)
    records: list[ExtractedPurchaseLine] = []
    rejects: list[ExtractReject] = []

    with source_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        _require_columns(reader.fieldnames, source_path)

        for source_row_number, raw_row in enumerate(reader, start=2):
            parsed = _parse_row(
                raw_row=raw_row,
                sheet_id=sheet_id,
                source_row_number=source_row_number,
                extracted_at=extracted_at,
            )
            if isinstance(parsed, ExtractReject):
                rejects.append(parsed)
            else:
                records.append(parsed)

    return ExtractResult(
        sheet_id=sheet_id,
        source_path=str(source_path),
        records=tuple(records),
        rejects=tuple(rejects),
    )


def _require_columns(fieldnames: Sequence[str] | None, source_path: Path) -> None:
    if not fieldnames:
        raise ExtractError(f"{source_path} has no header row")

    missing = [column for column in SOURCE_COLUMNS if column not in fieldnames]
    if missing:
        raise ExtractError(
            f"{source_path} is missing required columns: {', '.join(missing)}"
        )


def _parse_row(
    raw_row: dict[str, str],
    sheet_id: str,
    source_row_number: int,
    extracted_at: datetime,
) -> ExtractedPurchaseLine | ExtractReject:
    commodity = _clean_text(raw_row.get("COMMODITY"))
    vendor_code = _clean_text(raw_row.get("VENDOR_CODE"))
    purchase_order = _clean_text(raw_row.get("PURCHASE_ORDER"))

    if commodity is None:
        return _reject(sheet_id, source_row_number, "missing commodity", raw_row)
    if vendor_code is None:
        return _reject(sheet_id, source_row_number, "missing vendor_code", raw_row)
    if purchase_order is None:
        return _reject(sheet_id, source_row_number, "missing purchase_order", raw_row)

    try:
        quantity = _parse_decimal(raw_row.get("QUANTITY"), "quantity")
        unit_price = _parse_decimal(raw_row.get("UNIT_PRICE"), "unit_price")
        item_total_amount = _parse_decimal(
            raw_row.get("ITM_TOT_AM"), "item_total_amount"
        )
        award_date = _parse_date(raw_row.get("AWARD_DATE"))
    except ValueError as exc:
        return _reject(sheet_id, source_row_number, str(exc), raw_row)

    return ExtractedPurchaseLine(
        sheet_id=sheet_id,
        source_row_number=source_row_number,
        commodity=commodity,
        quantity=quantity,
        unit_of_measure=_clean_text(raw_row.get("UNIT_OF_MEASURE")),
        unit_of_measure_desc=_clean_text(raw_row.get("UNIT_OF_MEAS_DESC")),
        unit_price=unit_price,
        item_total_amount=item_total_amount,
        award_date=award_date,
        vendor_code=vendor_code,
        purchase_order=purchase_order,
        extracted_at=extracted_at,
    )


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _parse_decimal(value: str | None, field_name: str) -> Decimal:
    cleaned = _clean_text(value)
    if cleaned is None:
        raise ValueError(f"missing {field_name}")
    try:
        return Decimal(cleaned.replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError(f"invalid {field_name}: {value}") from exc


def _parse_date(value: str | None) -> date:
    cleaned = _clean_text(value)
    if cleaned is None:
        raise ValueError("missing award_date")
    try:
        return datetime.strptime(cleaned, DATE_FORMAT).date()
    except ValueError as exc:
        raise ValueError(f"invalid award_date: {value}") from exc


def _reject(
    sheet_id: str,
    source_row_number: int,
    reason: str,
    raw_row: dict[str, str],
) -> ExtractReject:
    return ExtractReject(
        sheet_id=sheet_id,
        source_row_number=source_row_number,
        reason=reason,
        raw_row=dict(raw_row),
    )
