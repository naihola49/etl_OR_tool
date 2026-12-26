## Mental Model

Discrete steps --> ETL functions should be STATELESS

Extract --> Hot Bucket --> Transform --> Hot Bucket --> Load --> DuckDB [persisted information]

Airflow orchestrator orchestrates this process by dispatching tasks to Redis (as a message broker), in which different celery workers (different processes) can receive and carry out the work.