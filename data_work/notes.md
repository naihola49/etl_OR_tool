## Mental Model

Discrete steps --> ETL functions should be STATELESS

Extract --> Hot Bucket --> Transform --> Hot Bucket --> Load --> DuckDB [persisted information]

Airflow orchestrator orchestrates this process by dispatching tasks to Redis (as a message broker), in which different celery workers (different processes) can receive and carry out the work.

12/26:
Implementing a quasi-storage using JSON files. The goal is to keep each ETL step stateless, and state between each step will be stored in these hot-storages. In production, I would switch to a GCS/AWS bucket but to keep things convenient, using JSON files locally will be the easiest implement.

extract --> JSON --> transform etc 

12/28:
Extract logic: noticed that many commodities have NULL values in price, quantity and unit of measure. Deciding to drop these; when testing using CLI script, found that it drops ~9% of total commodities.

Selling-decision logic comes after LOAD. Requires current prices (last month's finalized) and the new pricing sheet offered.

