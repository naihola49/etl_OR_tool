# ETL and OR tool

Building ETL system and operations tool to detect margin erosion based on changed vendor pricing. I pulled a commodities prices dataset from kaggle and have chunked it by month to simulate sheet arrivals. This readme contains the mathematical logic as well as system design

The goal of this package is to keep profit margins above a set lower bound subject to changing prices. Some needed steps (assuming ETL has been completed):

## Data:
Pulled from: https://catalog.data.gov/dataset/purchase-order-quantity-price-detail-for-commodity-goods-procurements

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

