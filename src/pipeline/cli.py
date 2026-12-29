"""Local CLI for exercising the package against simulated inbox sheets.

The inbox, warehouse, and MinIO settings live here, not in the stage
functions. Extract and transform results are stored in MinIO so later
stages can run in another process.
"""

from __future__ import annotations

import argparse
import csv
from collections.abc import Callable
from pathlib import Path

from pipeline.extract import ExtractError, extract_sheet
from pipeline.load import LoadError, load_sheet
from pipeline.margin import MarginError
from pipeline.object_store import MinioObjectStore, ObjectStore, ObjectStoreError
from pipeline.schemas import ExtractedPurchaseLine, ExtractResult
from pipeline.selling import read_template_prices, score_period
from pipeline.staging import (
    StagingError,
    extracted_object_key,
    list_extracted_sheet_ids,
    list_transformed_sheet_ids,
    read_extract_result_from_store,
    read_transform_result_from_store,
    transformed_object_key,
    write_extract_result_to_store,
    write_transform_result_to_store,
)
from pipeline.transform import transform_sheet

DEFAULT_INBOX = Path("data/inbox")
DEFAULT_TESTING_DIR = Path("data/testing")
DEFAULT_DATABASE = Path("data/warehouse.duckdb")
DEFAULT_TEMPLATE = Path("data/testing/top_commodity_prices.csv")
EXTRACT_CSV_COLUMNS = (
    "sheet_id",
    "source_row_number",
    "commodity",
    "quantity",
    "unit_of_measure",
    "unit_of_measure_desc",
    "unit_price",
    "item_total_amount",
    "award_date",
    "vendor_code",
    "purchase_order",
    "extracted_at",
)


def extract_inbox(
    inbox: Path,
    sheet_ids: list[str] | None = None,
    output_dir: Path = DEFAULT_TESTING_DIR,
    store: ObjectStore | None = None,
) -> int:
    object_store = store or MinioObjectStore()
    sheet_paths = _sheet_paths(inbox, sheet_ids)
    total_records = 0
    total_rejects = 0

    for sheet_path in sheet_paths:
        result = extract_sheet(sheet_path, sheet_id=sheet_path.stem)
        csv_path = _write_extract_csv(result, output_dir / f"{result.sheet_id}.csv")
        object_key = write_extract_result_to_store(object_store, result)
        total_records += len(result.records)
        total_rejects += len(result.rejects)
        print(
            f"{result.sheet_id}: "
            f"{len(result.records)} records, {len(result.rejects)} rejects "
            f"-> {object_key} ({csv_path})"
        )
        for reject in result.rejects[:5]:
            print(f"  reject row {reject.source_row_number}: {reject.reason}")

    print(
        f"Extracted {len(sheet_paths)} sheets: "
        f"{total_records} records, {total_rejects} rejects"
    )
    return 1 if total_rejects else 0


def transform_staging(
    sheet_ids: list[str] | None = None,
    store: ObjectStore | None = None,
) -> int:
    object_store = store or MinioObjectStore()
    selected = _selected_sheet_ids(
        sheet_ids,
        list_extracted_sheet_ids(object_store),
        missing_label="Extracted sheet not found",
        empty_label="No extracted JSON sheets found",
        store=object_store,
        key_for=_extracted_key,
    )
    total_prices = 0
    total_excluded = 0

    for sheet_id in selected:
        extracted = read_extract_result_from_store(object_store, sheet_id)
        transformed = transform_sheet(extracted.sheet_id, extracted.records)
        object_key = write_transform_result_to_store(object_store, transformed)
        total_prices += len(transformed.prices)
        total_excluded += transformed.excluded_count
        print(
            f"{transformed.sheet_id}: "
            f"{len(transformed.prices)} prices, "
            f"{transformed.excluded_count} excluded -> {object_key}"
        )

    print(
        f"Transformed {len(selected)} sheets: "
        f"{total_prices} prices, {total_excluded} excluded"
    )
    return 0


def load_staging(
    database: Path,
    sheet_ids: list[str] | None = None,
    store: ObjectStore | None = None,
) -> int:
    object_store = store or MinioObjectStore()
    selected = _selected_sheet_ids(
        sheet_ids,
        list_transformed_sheet_ids(object_store),
        missing_label="Transformed sheet not found",
        empty_label="No transformed JSON sheets found",
        store=object_store,
        key_for=_transformed_key,
    )
    total_prices = 0

    for sheet_id in selected:
        loaded = read_transform_result_from_store(object_store, sheet_id)
        load_sheet(database, loaded)
        total_prices += len(loaded.prices)
        print(f"{loaded.sheet_id}: {len(loaded.prices)} prices -> {database}")

    print(f"Loaded {len(selected)} sheets: {total_prices} prices")
    return 0


def score_staging(
    database: Path,
    template_path: Path,
    sheet_ids: list[str] | None = None,
    store: ObjectStore | None = None,
) -> int:
    object_store = store or MinioObjectStore()
    selected = _selected_sheet_ids(
        sheet_ids,
        list_transformed_sheet_ids(object_store),
        missing_label="Transformed sheet not found",
        empty_label="No transformed JSON sheets found",
        store=object_store,
        key_for=_transformed_key,
    )
    template_prices = read_template_prices(template_path)
    total_decisions = 0

    for sheet_id in selected:
        transformed = read_transform_result_from_store(object_store, sheet_id)
        period_keys = {
            (commodity, unit)
            for commodity, unit, period in template_prices
            if period == transformed.sheet_id
        }
        prices = [
            price
            for price in transformed.prices
            if (price.commodity, price.unit_of_measure) in period_keys
        ]
        scored = score_period(
            database,
            transformed.sheet_id,
            prices,
            template_path,
        )
        total_decisions += len(scored)
        print(f"{transformed.sheet_id}: {len(scored)} selling prices -> {database}")

    print(f"Scored {len(selected)} sheets: {total_decisions} selling prices")
    return 0


def run_pipeline(
    inbox: Path,
    sheet_ids: list[str] | None,
    output_dir: Path,
    database: Path,
    template_path: Path,
    store: ObjectStore | None = None,
) -> int:
    object_store = store or MinioObjectStore()
    extract_status = extract_inbox(inbox, sheet_ids, output_dir, object_store)
    transform_staging(sheet_ids, object_store)
    load_staging(database, sheet_ids, object_store)
    score_staging(database, template_path, sheet_ids, object_store)
    return extract_status


def _write_extract_csv(result: ExtractResult, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXTRACT_CSV_COLUMNS)
        writer.writeheader()
        for record in result.records:
            writer.writerow(_record_to_row(record))
    return destination


def _record_to_row(record: ExtractedPurchaseLine) -> dict[str, str]:
    return {
        "sheet_id": record.sheet_id,
        "source_row_number": str(record.source_row_number),
        "commodity": record.commodity,
        "quantity": str(record.quantity),
        "unit_of_measure": record.unit_of_measure or "",
        "unit_of_measure_desc": record.unit_of_measure_desc or "",
        "unit_price": str(record.unit_price),
        "item_total_amount": str(record.item_total_amount),
        "award_date": record.award_date.isoformat(),
        "vendor_code": record.vendor_code,
        "purchase_order": record.purchase_order,
        "extracted_at": record.extracted_at.isoformat(),
    }


def _sheet_paths(inbox: Path, sheet_ids: list[str] | None) -> list[Path]:
    if not inbox.is_dir():
        raise ExtractError(f"Inbox not found: {inbox}")

    if sheet_ids:
        sheet_paths = []
        for sheet_id in sheet_ids:
            sheet_path = inbox / f"{sheet_id}.csv"
            if not sheet_path.is_file():
                raise ExtractError(f"Sheet not found: {sheet_path}")
            sheet_paths.append(sheet_path)
        return sheet_paths

    sheet_paths = sorted(inbox.glob("*.csv"))
    if not sheet_paths:
        raise ExtractError(f"No CSV sheets found in {inbox}")
    return sheet_paths


def _extracted_key(sheet_id: str) -> str:
    return extracted_object_key(sheet_id)


def _transformed_key(sheet_id: str) -> str:
    return transformed_object_key(sheet_id)


def _selected_sheet_ids(
    sheet_ids: list[str] | None,
    available: list[str],
    *,
    missing_label: str,
    empty_label: str,
    store: ObjectStore,
    key_for: Callable[[str], str],
) -> list[str]:
    if sheet_ids:
        selected = []
        for sheet_id in sheet_ids:
            key = key_for(sheet_id)
            if not store.exists(key):
                raise StagingError(f"{missing_label}: {key}")
            selected.append(sheet_id)
        return selected

    if not available:
        raise StagingError(empty_label)
    return available


def _add_sheet_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--sheet",
        action="append",
        dest="sheets",
        help="Sheet id, for example 2009-10. Repeat to select more than one.",
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run pipeline stages locally.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    extract_parser = subparsers.add_parser(
        "extract",
        help="Extract one inbox sheet or every sheet in the inbox.",
    )
    extract_parser.add_argument("--inbox", type=Path, default=DEFAULT_INBOX)
    extract_parser.add_argument("--out-dir", type=Path, default=DEFAULT_TESTING_DIR)
    _add_sheet_argument(extract_parser)

    transform_parser = subparsers.add_parser(
        "transform",
        help="Transform extracted JSON sheets into price JSON.",
    )
    _add_sheet_argument(transform_parser)

    load_parser = subparsers.add_parser(
        "load",
        help="Load transformed JSON sheets into DuckDB.",
    )
    load_parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    _add_sheet_argument(load_parser)

    score_parser = subparsers.add_parser(
        "score",
        help="Score template commodities and persist selling prices.",
    )
    score_parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    score_parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    _add_sheet_argument(score_parser)

    run_parser = subparsers.add_parser(
        "run",
        help="Extract, transform, load, and score the selected inbox sheets.",
    )
    run_parser.add_argument("--inbox", type=Path, default=DEFAULT_INBOX)
    run_parser.add_argument("--out-dir", type=Path, default=DEFAULT_TESTING_DIR)
    run_parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    run_parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    _add_sheet_argument(run_parser)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    try:
        if args.command == "extract":
            raise SystemExit(extract_inbox(args.inbox, args.sheets, args.out_dir))
        if args.command == "transform":
            raise SystemExit(transform_staging(args.sheets))
        if args.command == "load":
            raise SystemExit(load_staging(args.database, args.sheets))
        if args.command == "score":
            raise SystemExit(
                score_staging(
                    args.database,
                    args.template,
                    args.sheets,
                )
            )
        if args.command == "run":
            raise SystemExit(
                run_pipeline(
                    args.inbox,
                    args.sheets,
                    args.out_dir,
                    args.database,
                    args.template,
                )
            )
    except (
        ExtractError,
        StagingError,
        LoadError,
        MarginError,
        ObjectStoreError,
    ) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
