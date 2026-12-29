"""Persist stage results as JSON so the next stage can run in another process.

Extract and transform stay in-memory. Callers write those results to MinIO
and read them back later. Local JSON helpers remain for contract tests.
Decimal values are stored as strings so prices do not become JSON floats.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pipeline.object_store import ObjectStore, ObjectStoreError
from pipeline.schemas import (
    CommodityPrice,
    ExtractedPurchaseLine,
    ExtractReject,
    ExtractResult,
    TransformResult,
)

EXTRACTED_DIRNAME = "extracted"
TRANSFORMED_DIRNAME = "transformed"


class StagingError(ValueError):
    """Raised when a stage result cannot be written or read."""


def extracted_result_path(staging_dir: str | Path, sheet_id: str) -> Path:
    return Path(staging_dir) / EXTRACTED_DIRNAME / f"{_safe_sheet_id(sheet_id)}.json"


def transformed_result_path(staging_dir: str | Path, sheet_id: str) -> Path:
    return Path(staging_dir) / TRANSFORMED_DIRNAME / f"{_safe_sheet_id(sheet_id)}.json"


def write_extract_result(result: ExtractResult, destination: str | Path) -> Path:
    return _write_json(Path(destination), _extract_result_to_dict(result))


def read_extract_result(source: str | Path) -> ExtractResult:
    payload = _read_json(Path(source))
    return _extract_result_from_dict(payload, Path(source))


def write_transform_result(result: TransformResult, destination: str | Path) -> Path:
    return _write_json(Path(destination), _transform_result_to_dict(result))


def read_transform_result(source: str | Path) -> TransformResult:
    payload = _read_json(Path(source))
    return _transform_result_from_dict(payload, Path(source))


def extracted_object_key(sheet_id: str) -> str:
    return f"{EXTRACTED_DIRNAME}/{_safe_sheet_id(sheet_id)}.json"


def transformed_object_key(sheet_id: str) -> str:
    return f"{TRANSFORMED_DIRNAME}/{_safe_sheet_id(sheet_id)}.json"


def write_extract_result_to_store(store: ObjectStore, result: ExtractResult) -> str:
    key = extracted_object_key(result.sheet_id)
    _put_json(store, key, _extract_result_to_dict(result))
    return key


def read_extract_result_from_store(store: ObjectStore, sheet_id: str) -> ExtractResult:
    key = extracted_object_key(sheet_id)
    return _extract_result_from_dict(_get_json(store, key), Path(key))


def write_transform_result_to_store(store: ObjectStore, result: TransformResult) -> str:
    key = transformed_object_key(result.sheet_id)
    _put_json(store, key, _transform_result_to_dict(result))
    return key


def read_transform_result_from_store(
    store: ObjectStore, sheet_id: str
) -> TransformResult:
    key = transformed_object_key(sheet_id)
    return _transform_result_from_dict(_get_json(store, key), Path(key))


def list_extracted_sheet_ids(store: ObjectStore) -> list[str]:
    return _sheet_ids_from_keys(store.list_keys(f"{EXTRACTED_DIRNAME}/"))


def list_transformed_sheet_ids(store: ObjectStore) -> list[str]:
    return _sheet_ids_from_keys(store.list_keys(f"{TRANSFORMED_DIRNAME}/"))


def _safe_sheet_id(sheet_id: str) -> str:
    cleaned = sheet_id.strip()
    if not cleaned or Path(cleaned).name != cleaned:
        raise StagingError(f"invalid sheet_id: {sheet_id}")
    return cleaned


def _write_json(destination: Path, payload: dict[str, object]) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(destination)
    return destination


def _read_json(source: Path) -> dict[str, object]:
    if not source.is_file():
        raise StagingError(f"Stage result not found: {source}")
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StagingError(f"{source} is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise StagingError(f"{source} must contain a JSON object")
    return payload


def _put_json(store: ObjectStore, key: str, payload: dict[str, object]) -> None:
    store.put_bytes(key, (json.dumps(payload, indent=2) + "\n").encode("utf-8"))


def _get_json(store: ObjectStore, key: str) -> dict[str, object]:
    try:
        raw = store.get_bytes(key)
    except ObjectStoreError as exc:
        raise StagingError(str(exc)) from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StagingError(f"{key} is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise StagingError(f"{key} must contain a JSON object")
    return payload


def _sheet_ids_from_keys(keys: list[str]) -> list[str]:
    sheet_ids: list[str] = []
    for key in keys:
        name = key.rsplit("/", 1)[-1]
        if name.endswith(".json"):
            sheet_ids.append(name[: -len(".json")])
    return sorted(sheet_ids)


def _extract_result_to_dict(result: ExtractResult) -> dict[str, object]:
    return {
        "sheet_id": result.sheet_id,
        "source_path": result.source_path,
        "records": [_purchase_line_to_dict(record) for record in result.records],
        "rejects": [_reject_to_dict(reject) for reject in result.rejects],
    }


def _extract_result_from_dict(
    payload: dict[str, object], source: Path
) -> ExtractResult:
    records = _require_list(payload, "records", source)
    rejects = _require_list(payload, "rejects", source)
    return ExtractResult(
        sheet_id=_require_str(payload, "sheet_id", source),
        source_path=_require_str(payload, "source_path", source),
        records=tuple(
            _purchase_line_from_dict(_require_object(item, source), source)
            for item in records
        ),
        rejects=tuple(
            _reject_from_dict(_require_object(item, source), source) for item in rejects
        ),
    )


def _transform_result_to_dict(result: TransformResult) -> dict[str, object]:
    return {
        "sheet_id": result.sheet_id,
        "prices": [_commodity_price_to_dict(price) for price in result.prices],
        "excluded_count": result.excluded_count,
    }


def _transform_result_from_dict(
    payload: dict[str, object], source: Path
) -> TransformResult:
    prices = _require_list(payload, "prices", source)
    return TransformResult(
        sheet_id=_require_str(payload, "sheet_id", source),
        prices=tuple(
            _commodity_price_from_dict(_require_object(item, source), source)
            for item in prices
        ),
        excluded_count=_require_int(payload, "excluded_count", source),
    )


def _purchase_line_to_dict(record: ExtractedPurchaseLine) -> dict[str, object]:
    return {
        "sheet_id": record.sheet_id,
        "source_row_number": record.source_row_number,
        "commodity": record.commodity,
        "quantity": str(record.quantity),
        "unit_of_measure": record.unit_of_measure,
        "unit_of_measure_desc": record.unit_of_measure_desc,
        "unit_price": str(record.unit_price),
        "item_total_amount": str(record.item_total_amount),
        "award_date": record.award_date.isoformat(),
        "vendor_code": record.vendor_code,
        "purchase_order": record.purchase_order,
        "extracted_at": record.extracted_at.isoformat(),
    }


def _purchase_line_from_dict(
    payload: dict[str, object], source: Path
) -> ExtractedPurchaseLine:
    return ExtractedPurchaseLine(
        sheet_id=_require_str(payload, "sheet_id", source),
        source_row_number=_require_int(payload, "source_row_number", source),
        commodity=_require_str(payload, "commodity", source),
        quantity=_require_decimal(payload, "quantity", source),
        unit_of_measure=_optional_str(payload, "unit_of_measure", source),
        unit_of_measure_desc=_optional_str(payload, "unit_of_measure_desc", source),
        unit_price=_require_decimal(payload, "unit_price", source),
        item_total_amount=_require_decimal(payload, "item_total_amount", source),
        award_date=_require_date(payload, "award_date", source),
        vendor_code=_require_str(payload, "vendor_code", source),
        purchase_order=_require_str(payload, "purchase_order", source),
        extracted_at=_require_datetime(payload, "extracted_at", source),
    )


def _reject_to_dict(reject: ExtractReject) -> dict[str, object]:
    return {
        "sheet_id": reject.sheet_id,
        "source_row_number": reject.source_row_number,
        "reason": reject.reason,
        "raw_row": dict(reject.raw_row),
    }


def _reject_from_dict(payload: dict[str, object], source: Path) -> ExtractReject:
    raw_row = payload.get("raw_row")
    if not isinstance(raw_row, dict) or not all(
        isinstance(key, str) and isinstance(value, str)
        for key, value in raw_row.items()
    ):
        raise StagingError(f"{source} reject raw_row must be an object of strings")
    return ExtractReject(
        sheet_id=_require_str(payload, "sheet_id", source),
        source_row_number=_require_int(payload, "source_row_number", source),
        reason=_require_str(payload, "reason", source),
        raw_row=dict(raw_row),
    )


def _commodity_price_to_dict(price: CommodityPrice) -> dict[str, object]:
    return {
        "sheet_id": price.sheet_id,
        "period": price.period,
        "commodity": price.commodity,
        "unit_of_measure": price.unit_of_measure,
        "unit_of_measure_desc": price.unit_of_measure_desc,
        "observation_count": price.observation_count,
        "unit_price": str(price.unit_price),
        "conversion_flagged": price.conversion_flagged,
    }


def _commodity_price_from_dict(
    payload: dict[str, object], source: Path
) -> CommodityPrice:
    return CommodityPrice(
        sheet_id=_require_str(payload, "sheet_id", source),
        period=_require_str(payload, "period", source),
        commodity=_require_str(payload, "commodity", source),
        unit_of_measure=_require_str(payload, "unit_of_measure", source),
        unit_of_measure_desc=_optional_str(payload, "unit_of_measure_desc", source),
        observation_count=_require_int(payload, "observation_count", source),
        unit_price=_require_decimal(payload, "unit_price", source),
        conversion_flagged=_optional_bool(payload, "conversion_flagged", source),
    )


def _require_object(value: object, source: Path) -> dict[str, object]:
    if not isinstance(value, dict):
        raise StagingError(f"{source} contains a non-object item")
    return value


def _require_list(payload: dict[str, object], key: str, source: Path) -> list[object]:
    value = payload.get(key)
    if not isinstance(value, list):
        raise StagingError(f"{source} field {key} must be a list")
    return value


def _require_str(payload: dict[str, object], key: str, source: Path) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise StagingError(f"{source} field {key} must be a string")
    return value


def _optional_bool(payload: dict[str, object], key: str, source: Path) -> bool:
    if key not in payload:
        return False
    value = payload.get(key)
    if not isinstance(value, bool):
        raise StagingError(f"{source} field {key} must be a boolean")
    return value


def _optional_str(payload: dict[str, object], key: str, source: Path) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise StagingError(f"{source} field {key} must be a string or null")
    return value


def _require_int(payload: dict[str, object], key: str, source: Path) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise StagingError(f"{source} field {key} must be an integer")
    return value


def _require_decimal(payload: dict[str, object], key: str, source: Path) -> Decimal:
    value = payload.get(key)
    if not isinstance(value, str):
        raise StagingError(f"{source} field {key} must be a decimal string")
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise StagingError(f"{source} field {key} is not a decimal: {value}") from exc


def _require_date(payload: dict[str, object], key: str, source: Path) -> date:
    value = _require_str(payload, key, source)
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise StagingError(f"{source} field {key} is not a date: {value}") from exc


def _require_datetime(payload: dict[str, object], key: str, source: Path) -> datetime:
    value = _require_str(payload, key, source)
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise StagingError(f"{source} field {key} is not a datetime: {value}") from exc
