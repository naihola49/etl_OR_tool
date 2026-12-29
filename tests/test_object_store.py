"""Tests for MinIO-backed stage storage."""

from __future__ import annotations

from decimal import Decimal

import pytest

from pipeline.extract import extract_sheet
from pipeline.object_store import (
    MemoryObjectStore,
    MinioObjectStore,
    MinioSettings,
    ObjectStoreError,
    minio_available,
)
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


def test_extract_and_transform_round_trip_through_object_store(
    write_sheet, make_row
) -> None:
    source = write_sheet(
        [
            make_row(
                COMMODITY="20811",
                QUANTITY="1",
                UNIT_OF_MEASURE="PK",
                UNIT_OF_MEAS_DESC="Pack",
                UNIT_PRICE="100.00",
                ITM_TOT_AM="100.00",
            )
        ]
    )
    store = MemoryObjectStore()
    extracted = extract_sheet(source, sheet_id="2009-10")
    write_extract_result_to_store(store, extracted)
    source.unlink()

    loaded = read_extract_result_from_store(store, "2009-10")
    transformed = transform_sheet(loaded.sheet_id, loaded.records)
    write_transform_result_to_store(store, transformed)
    priced = read_transform_result_from_store(store, "2009-10")

    assert loaded == extracted
    assert loaded.records[0].unit_of_measure == "PK"
    assert priced.prices[0].unit_of_measure == "EA"
    assert priced.prices[0].unit_price == Decimal("10.00")
    assert priced.prices[0].conversion_flagged is True
    assert list_extracted_sheet_ids(store) == ["2009-10"]
    assert list_transformed_sheet_ids(store) == ["2009-10"]
    assert extracted_object_key("2009-10") == "extracted/2009-10.json"
    assert transformed_object_key("2009-10") == "transformed/2009-10.json"


def test_missing_store_object_raises_staging_error() -> None:
    store = MemoryObjectStore()

    with pytest.raises(StagingError, match="Stage result not found"):
        read_extract_result_from_store(store, "2009-10")


def test_object_store_rejects_unsafe_keys() -> None:
    store = MemoryObjectStore()

    with pytest.raises(ObjectStoreError, match="invalid object key"):
        store.put_bytes("../extracted/2009-10.json", b"{}")


@pytest.mark.skipif(not minio_available(), reason="MinIO is not running")
def test_minio_round_trips_extract_json(write_sheet, make_row) -> None:
    source = write_sheet([make_row()])
    extracted = extract_sheet(source, sheet_id="2009-10")
    settings = MinioSettings.from_env()
    store = MinioObjectStore(
        MinioSettings(
            endpoint_url=settings.endpoint_url,
            access_key=settings.access_key,
            secret_key=settings.secret_key,
            bucket="etl-staging-test",
            region=settings.region,
        )
    )

    write_extract_result_to_store(store, extracted)
    loaded = read_extract_result_from_store(store, "2009-10")

    assert loaded == extracted
