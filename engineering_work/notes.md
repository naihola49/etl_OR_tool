## Designing the Directed Acyclic Graph for the pipeline

- Extract -> Local Storage -> Transform -> Local Storage -> Load
    - Each function is stateless by design. I want to similar execution and resulting output patterns, therefore controlling the "machine" of the pipeline, each step being stateless, guarantees this specification. The resulting path to tractable execution is tailoring inputs such that they align with the functions I have created.
    - ETL is modeled as a DAG, with new information flowing through each stage of the pipeline. 

- Technology stack:
    - Airflow orchestrator: The "brain" responsible for delegating tasks. Understands current step in the ETL pipeline and then communicates to message broker. Responsible for delegation.
    - Redis [Message Broker]: The queue responsible for dispatching tasks. Task order is assigned by Airflow, loaded into the Redis Queue (FIFO order), to be dispatched to our backend.
    - Celery Workers: Parallel processing, consumes tasks from redis. Allows for heavy I/O tasks to be processed parallely, rather than consecutively/sequentially, dropping latency within the application.
    - Docker: Containerization and OS-execution. Solves the "works on my machine" problem by saving a snapshot of dependencies (working with uv.lock and pyproject.toml files). It also helps support horizontal scaling; if this application was used in production, a copy of our container can be dispatched to another machine allowing for increased service-demand smoothing.