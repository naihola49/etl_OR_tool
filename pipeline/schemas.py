"""Contracts between pipeline stages.

Extract emits `ExtractedPurchaseLine` records. Transform should consume
that schema and nothing about CSV layout or inbox folders.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


SOURCE_COLUMNS = (
    "COMMODITY",
    "QUANTITY",
    "UNIT_OF_MEASURE",
    "UNIT_OF_MEAS_DESC",
    "UNIT_PRICE",
    "ITM_TOT_AM",
    "PURCHASE_ORDER",
    "AWARD_DATE",
    "VENDOR_CODE",
)


@dataclass(frozen=True)
class ExtractedPurchaseLine:
    sheet_id: str
    source_row_number: int
    commodity: str
    quantity: Decimal
    unit_of_measure: str | None
    unit_of_measure_desc: str | None
    unit_price: Decimal
    item_total_amount: Decimal
    award_date: date
    vendor_code: str
    purchase_order: str
    extracted_at: datetime


@dataclass(frozen=True)
class ExtractReject:
    sheet_id: str
    source_row_number: int
    reason: str
    raw_row: dict[str, str]


@dataclass(frozen=True)
class ExtractResult:
    sheet_id: str
    source_path: str
    records: tuple[ExtractedPurchaseLine, ...]
    rejects: tuple[ExtractReject, ...]

    @property
    def row_count(self) -> int:
        return len(self.records) + len(self.rejects)
