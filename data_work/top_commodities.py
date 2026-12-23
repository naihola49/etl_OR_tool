"""Rank commodities by how many months they appear in.

This is a selection step for later p_i / s_{i-1} work. It does not
standardize quantity or compute margins.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = REPO_ROOT / "data" / "inbox"
DATE_FORMAT = "%m/%d/%Y"


def load_purchases(source: Path) -> pd.DataFrame:
    if source.is_dir():
        frames = [pd.read_csv(path, dtype=str) for path in sorted(source.glob("*.csv"))]
        if not frames:
            raise FileNotFoundError(f"No CSV sheets found in {source}")
        frame = pd.concat(frames, ignore_index=True)
    else:
        frame = pd.read_csv(source, dtype=str)
    frame["COMMODITY"] = frame["COMMODITY"].fillna("").str.strip()
    frame["COMMODITY_DESCRIPTION"] = (
        frame["COMMODITY_DESCRIPTION"].fillna("").str.strip()
    )
    frame["award_month"] = pd.to_datetime(
        frame["AWARD_DATE"], format=DATE_FORMAT, errors="coerce"
    ).dt.to_period("M")
    frame["unit_price"] = pd.to_numeric(
        frame["UNIT_PRICE"].str.replace(",", "", regex=False),
        errors="coerce",
    )
    return frame[frame["COMMODITY"] != ""]


def top_commodities_by_month(frame: pd.DataFrame, limit: int = 20) -> pd.DataFrame:
    named = frame.loc[:, ["COMMODITY", "COMMODITY_DESCRIPTION"]].copy()
    named["COMMODITY_DESCRIPTION"] = named["COMMODITY_DESCRIPTION"].mask(
        named["COMMODITY_DESCRIPTION"] == ""
    )
    named = (
        named.sort_values("COMMODITY_DESCRIPTION", na_position="last")
        .drop_duplicates("COMMODITY")
        .rename(
            columns={
                "COMMODITY": "commodity",
                "COMMODITY_DESCRIPTION": "commodity_name",
            }
        )
    )
    months = pd.DataFrame(
        frame.groupby("COMMODITY", as_index=False)["award_month"].nunique()
    ).rename(columns={"COMMODITY": "commodity", "award_month": "total_months"})
    prices = pd.DataFrame(
        frame.loc[frame["unit_price"] > 0]
        .groupby("COMMODITY", as_index=False)["unit_price"]
        .median()
    ).rename(columns={"COMMODITY": "commodity", "unit_price": "price"})
    row_counts = pd.DataFrame(frame.groupby("COMMODITY", as_index=False).size()).rename(
        columns={"COMMODITY": "commodity", "size": "row_count"}
    )

    ranked = (
        named.merge(months, on="commodity")
        .merge(prices, on="commodity", how="left")
        .merge(row_counts, on="commodity")
        .sort_values(
            ["total_months", "row_count", "commodity"],
            ascending=[False, False, True],
        )
        .head(limit)
        .reset_index(drop=True)
    )
    ranked.insert(0, "rank", ranked.index + 1)
    return ranked[["rank", "commodity", "commodity_name", "price", "total_months"]]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--limit", type=int, default=20)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    frame = load_purchases(args.source)
    result = top_commodities_by_month(frame, limit=args.limit)
    pd.set_option("display.max_rows", args.limit)
    pd.set_option("display.max_colwidth", 60)
    pd.set_option("display.width", 120)
    print(result.to_string(index=False))


if __name__ == "__main__":
    main()
