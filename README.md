# ETL and OR tool

Building ETL system and operations tool to detect margin erosion based on changed vendor pricing. I pulled a commodities prices dataset from data.gov and have chunked it by month to simulate sheet arrivals. This readme contains the mathematical logic as well as system design

The goal of this package is to keep profit margins above a set lower bound subject to changing prices. Some needed steps (assuming ETL has been completed):

## Data:

Pulled from: https://catalog.data.gov/dataset/purchase-order-quantity-price-detail-for-commodity-goods-procurements

Two extract sheets are included for quick testing:

- `data/testing/2009-10.csv`
- `data/testing/2009-11.csv`

These are extract-stage outputs for October and November 2009. The rest of `data/` stays local.

## Notation

- $i$: current, $i$th period, used as time index
- $p$: prices offered by vendor (COST)
- $s$: prices sold by user (REVENUE)
- $d$: $(s - p) / s$. captures margin percentages of commodity
- $d_i$: $(s_{i-1} - p_i) / s_{i-1}$. current period's margin
- $d_{i-1}$: $(s_{i-1} - p_{i-1}) / s_{i-1}$. last period's margin
- $d_{min}$: margin lower bound

## Formulation

- Standardize quantity per commodity. Assume each commodity is binned properly. Standardized commodity becomes $p_i$.
- Find $d_i$, $d_{i-1}$.
- If $d_i \geq d_{i-1}$, do not change prices.
  - The logic is to prevent extreme price drift.
  - Set $s_i = s_{i-1}$. This is the update rule.
  - FUTURE FEATURE: potentially add an insertion point allowing the user to set a desired $s_i$ (margin) used for comparison.
- If $d_i < d_{i-1}$, price change is needed.
  - Check $d_i > d_{min}$. If untrue, set flag. Flag as unprofitable.
  - Increase $s_i$ such that $d_i = d_{i-1}$.
    - Problem becomes new formula: $(X - p_i) / X = d_{i-1}$
    - Solve for $X$. $d_{i-1}$ is a percentage, and $p_i$ is known so solving for one variable.
    - $X = p_i / (1 - d_{i-1})$
    - Set $s_i = X$. This is the update rule.
- After $s_i$ is finalized, the next period uses that value as $s_i$ in the formulas above. The previous vendor price also rolls forward, so $p_{i-1}$ is last period's $p_i$.

## Price template

The algorithm reads one vendor price per top commodity, unit, and month. Selling price $s$ is not in the procurement sheets. The first period initializes $s_0 = p_0 / (1 - d_0)$ from the template, with starting margin $d_0 = 0.20$. After that period is stored, later periods roll forward the persisted selling price and vendor price.

Build the template from the top commodities:

```bash
uv run python data_work/build_price_template.py
```

This writes `data/testing/top_commodity_prices.csv` with columns `rank`, `commodity`, `commodity_name`, `unit_of_measure`, `period`, `vendor_price`, and `observation_count`.

## Setup

Run these commands from the repository root. Most of `data/` is local. The two extract sheets in `data/testing/` are stored in git for quick testing.

1. Install dependencies:

```bash
uv sync
```

2. Download the purchase-order CSV from the data link: https://catalog.data.gov/dataset/purchase-order-quantity-price-detail-for-commodity-goods-procurements
3. Rename the downloaded file to `export.csv` and place it in the repository root.
4. Split the snapshot into monthly sheets:

```bash
uv run python data_work/split_export.py
```

This writes one CSV per award month to `data/inbox/`, plus `data/inbox/manifest.json`.

5. Rank the commodities that appear in the most months. These are the candidates for later $p_i$ and $s_{i-1}$ sheets:

```bash
uv run python data_work/top_commodities.py
```

6. Build the monthly vendor-price template for those commodities:

```bash
uv run python data_work/build_price_template.py
```

This writes `data/testing/top_commodity_prices.csv`.

7. Create a local `.env` file:

```bash
AIRFLOW_UID=50000
FERNET_KEY=
AIRFLOW_IMAGE_NAME=etl_prac-airflow:latest
```

8. Start the stack:

```bash
docker compose up --build
```

Airflow is at http://localhost:8080 with login `airflow` / `airflow`. Trigger `commodity_price_etl` from the UI, or run:

```bash
docker compose exec airflow-apiserver airflow dags trigger commodity_price_etl --conf '{"sheet_ids":["2009-10","2009-11"]}'
```

Leave `sheet_ids` empty to process every CSV in `data/inbox/`. Stop the stack with `docker compose down`.

