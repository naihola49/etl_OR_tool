"""Airflow DAG for monthly commodity price sheets.

Extract and transform run per sheet in parallel. Load writes DuckDB one
sheet at a time. Score runs after every selected sheet is loaded, in
period order, using warehouse vendor prices.
"""

from __future__ import annotations

from datetime import datetime

from airflow.sdk import dag, get_current_context, task

from pipeline.tasks import (
    extract_sheet_to_store,
    list_inbox_sheet_ids,
    load_sheet_from_store,
    score_loaded_sheets,
    transform_sheet_from_store,
)


@dag(
    dag_id="commodity_price_etl",
    schedule=None,
    start_date=datetime(2009, 10, 1),
    catchup=False,
    tags=["etl", "commodity-prices"],
    params={"sheet_ids": []},
)
def commodity_price_etl():
    @task
    def list_sheets() -> list[str]:
        context = get_current_context()
        dag_run = context.get("dag_run")
        conf = dag_run.conf if dag_run is not None and dag_run.conf else {}
        params = context.get("params") or {}
        requested = conf.get("sheet_ids") or params.get("sheet_ids") or None
        if requested == []:
            requested = None
        return list_inbox_sheet_ids(sheet_ids=requested)

    @task
    def extract(sheet_id: str) -> str:
        return extract_sheet_to_store(sheet_id)

    @task
    def transform(sheet_id: str) -> str:
        return transform_sheet_from_store(sheet_id)

    @task(max_active_tis_per_dag=1)
    def load(sheet_id: str) -> str:
        return load_sheet_from_store(sheet_id)

    @task
    def score(sheet_ids: list[str]) -> int:
        return score_loaded_sheets(sheet_ids)

    sheet_ids = list_sheets()
    extracted = extract.expand(sheet_id=sheet_ids)
    transformed = transform.expand(sheet_id=extracted)
    loaded = load.expand(sheet_id=transformed)
    score(loaded)


commodity_price_etl()
