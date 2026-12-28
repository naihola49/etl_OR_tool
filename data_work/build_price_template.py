"""Build the monthly vendor-price template used by the margin algorithm.

The template keeps top commodities that have a usable unit price, one row
per commodity, unit, and period. Selling price is added later by the
margin roll-forward.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import pandas as pd

from pipeline.extract import extract_sheet
from pipeline.transform import transform_sheet

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from data_work.top_commodities import (  # noqa: E402
    load_purchases,
    top_commodities_by_month,
)

DEFAULT_INBOX = REPO_ROOT / "data" / "inbox"
DEFAULT_OUTPUT = REPO_ROOT / "data" / "testing" / "top_commodity_prices.csv"
TEMPLATE_COLUMNS = (
    "rank",
    "commodity",
    "commodity_name",
    "unit_of_measure",
    "period",
    "vendor_price",
    "observation_count",
)


def build_price_template(
    inbox: Path,
    output: Path,
    limit: int = 20,
) -> Path:
    ranked = top_commodities_by_month(load_purchases(inbox), limit=limit)
    commodities: dict[str, tuple[int, str]] = {}
    for rank, commodity, name, price, _months in ranked.itertuples(
        index=False, name=None
    ):
        if pd.notna(price):
            commodities[str(commodity)] = (int(rank), str(name))
    rows: list[dict[str, str]] = []

    for sheet_path in sorted(inbox.glob("*.csv")):
        extracted = extract_sheet(sheet_path, sheet_id=sheet_path.stem)
        transformed = transform_sheet(
            extracted.sheet_id,
            extracted.records,
            commodities=set(commodities),
        )
        for price in transformed.prices:
            rank, name = commodities[price.commodity]
            rows.append(
                {
                    "rank": str(rank),
                    "commodity": price.commodity,
                    "commodity_name": name,
                    "unit_of_measure": price.unit_of_measure,
                    "period": price.period,
                    "vendor_price": str(price.unit_price),
                    "observation_count": str(price.observation_count),
                }
            )

    rows.sort(
        key=lambda row: (
            int(row["rank"]),
            row["unit_of_measure"],
            row["period"],
        )
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=TEMPLATE_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return output


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inbox", type=Path, default=DEFAULT_INBOX)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--limit", type=int, default=20)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output = build_price_template(args.inbox, args.output, limit=args.limit)
    print(f"Wrote price template to {output}")


if __name__ == "__main__":
    main()
