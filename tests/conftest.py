"""Shared fixtures for pipeline tests."""

from __future__ import annotations

import csv
from collections.abc import Callable
from pathlib import Path

import pytest

SHEET_HEADER = [
    "COMMODITY",
    "COMMODITY_DESCRIPTION",
    "EXTENDED_DESCRIPTION",
    "QUANTITY",
    "UNIT_OF_MEASURE",
    "UNIT_OF_MEAS_DESC",
    "UNIT_PRICE",
    "ITM_TOT_AM",
    "MASTER_AGREEMENT",
    "CONTRACT_NAME",
    "PURCHASE_ORDER",
    "AWARD_DATE",
    "VENDOR_CODE",
    "LGL_NM",
    "AD_LN_1",
    "AD_LN_2",
    "CITY",
    "ST",
    "ZIP",
    "CTRY",
    "DATA_BUILD_DATE",
]


def valid_row(**overrides: str) -> dict[str, str]:
    row = {
        "COMMODITY": "20072421013",
        "COMMODITY_DESCRIPTION": "WINDBREAKER",
        "EXTENDED_DESCRIPTION": "",
        "QUANTITY": "3",
        "UNIT_OF_MEASURE": "EA",
        "UNIT_OF_MEAS_DESC": "Each",
        "UNIT_PRICE": "27.99",
        "ITM_TOT_AM": "83.97",
        "MASTER_AGREEMENT": "MA1",
        "CONTRACT_NAME": "Jackets",
        "PURCHASE_ORDER": "DO740009102001888",
        "AWARD_DATE": "10/20/2009",
        "VENDOR_CODE": "AUT8313360",
        "LGL_NM": "AUTHENTIC PROMOTIONS.COM",
        "AD_LN_1": "4640 MARCONI AVE",
        "AD_LN_2": "",
        "CITY": "SACRAMENTO",
        "ST": "CA",
        "ZIP": "95821",
        "CTRY": "US",
        "DATA_BUILD_DATE": "12/14/2026",
    }
    row.update(overrides)
    return row


@pytest.fixture
def make_row() -> Callable[..., dict[str, str]]:
    return valid_row


@pytest.fixture
def write_sheet(tmp_path: Path) -> Callable[..., Path]:
    def _write_sheet(
        rows: list[dict[str, str]],
        *,
        filename: str = "vendor_drop.csv",
        header: list[str] | None = None,
    ) -> Path:
        path = tmp_path / filename
        fieldnames = header or SHEET_HEADER
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=fieldnames, extrasaction="ignore"
            )
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
        return path

    return _write_sheet
