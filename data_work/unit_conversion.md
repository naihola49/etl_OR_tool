# Unit conversion

Extract keeps the source quantity, unit, and price. Transform converts
priceable rows for the top commodities onto one standard unit, then takes
the median converted unit price as `p_i`.

`factor_to_standard` means:

```text
standard_quantity = quantity * factor_to_standard
standard_unit_price = unit_price / factor_to_standard
```

Transform currently converts `unit_price` and groups on the converted unit.
Standard conversions use common US measures. Estimated conversions are
marked **fabricated**, flagged on the transformed price with
`conversion_flagged`, and should be treated as placeholders. These factors
were chosen for this dataset and ETL ease. In a real production environment
they would be confirmed with the business team.

## Observed units

| Unit | Description | Intermediate unit | Factor to intermediate | Source | Notes |
| --- | --- | --- | ---: | --- | --- |
| EA | Each | EA | 1 | standard | Discrete item count. |
| UNIT | Unit | EA | 1 | fabricated | Treated as the same discrete count as EA for software, computers, and network parts. |
| PK | Pack | EA | 10 | fabricated | Pack size is not in the source data. Placeholder assumes 10 each. |
| PKG | Package | EA | 10 | fabricated | Package size is not in the source data. Placeholder assumes 10 each. |
| BOX | Box | EA | 12 | fabricated | Box size is not in the source data. Placeholder assumes 12 each. |
| CASE | Case | EA | 24 | fabricated | Case size is not in the source data. Placeholder assumes 24 each. |
| BTL | Bottle | EA | 1 | fabricated | Treated as one container. Fill volume is unknown. |
| KIT | Kit | EA | 1 | fabricated | Treated as one kit. Kit contents are unknown. |
| RL | Roll | FT | 100 | fabricated | Roll length is not in the source data. Placeholder assumes 100 feet. |
| FT | Foot | FT | 1 | standard | Length. |
| LB | Pound | TON | 0.0005 | standard | US short ton = 2,000 pounds. |
| TON | Ton | TON | 1 | standard | Assumed US short ton. |
| SACK | Sack | TON | 0.047 | fabricated | Sack weight is not in the source data. Placeholder assumes 94 pounds. |
| CUYD | Cubic Yard | CUYD | 1 | standard | Volume. Density is needed to convert to TON. |
| YD | Yard | CUYD | 1 | fabricated | Source rows do not say linear or cubic. Placeholder treats YD as cubic yard for sand and gravel. |
| GAL | Gallon | GAL | 1 | standard | Volume. Density is needed to convert to mass. |
| CYL | Cylinder | CYL | 1 | standard | Cylinder size is unknown. |
| DEWR | Dewar | DEWR | 1 | standard | Dewar size is unknown. |
| LOT | Lot | LOT | 1 | standard | Lot is not a physical quantity. |
| DOL | Dollar | DOL | 1 | standard | Dollar is a pricing unit, not a physical quantity. |

If the intermediate unit already matches the commodity standard unit,
transform stops there. If it does not, transform applies a leftover factor
onto the commodity standard unit.

## Leftover conversions onto the commodity standard

Every leftover factor is fabricated and flagged.

| Commodity standard | Source or intermediate unit | Factor to standard | Notes |
| --- | --- | ---: | --- |
| EA | DOL | 1 | Dollar line treated as one each. |
| EA | LOT | 1 | One lot treated as one each. |
| EA | GAL | 1 | One gallon container treated as one each. |
| EA | FT | 0.1 | Placeholder assumes 10 feet = 1 each. |
| EA | RL | 10 | Chains RL to FT at 100, then FT to EA at 0.1. |
| TON | CUYD | 1.4 | Placeholder aggregate density, short tons per cubic yard. |
| TON | YD | 1.4 | Chains YD to CUYD at 1, then CUYD to TON at 1.4. |
| TON | EA | 0.025 | Placeholder assumes a 50 pound bag. |
| TON | UNIT | 0.025 | Same 50 pound placeholder as EA. |
| TON | LOT | 1 | One lot treated as one ton. |
| TON | DOL | 1 | Dollar line treated as one ton. |
| CYL | DEWR | 1 | One dewar treated as one cylinder. |
| CYL | EA | 1 | One each treated as one cylinder. |
| CYL | DOL | 1 | Dollar line treated as one cylinder. |
| CYL | TON | 20 | Placeholder assumes 20 lab cylinders per short ton. |

## Top commodities and units

| Rank | Commodity | Name | Priceable units | Standard unit |
| ---: | --- | --- | --- | --- |
| 1 | 54523 | Impact Tools, Air Powered | DOL, EA, PK, PKG | EA |
| 2 | 20811 | Application Software, Microcomputer | DOL, EA, LOT, UNIT | EA |
| 3 | 75077 | Sand and Gravel | CUYD, EA, LB, LOT, SACK, TON, YD | TON |
| 4 | 75052 | Flexible Base | CUYD, EA, LOT, TON, UNIT | TON |
| 5 | 40502303004 | E10 - ETHANOL | none | none |
| 6 | 40502304584 | E85 - ETHANOL | none | none |
| 7 | 4050935 | DIESEL FUEL (MOTOR FUEL) | none | none |
| 8 | 72582 | Two-Way Radio Supplies and Parts | EA, FT, PK, PKG, RL | EA |
| 9 | 47599 | Medical, Dental and Lab Supply | BOX, CASE, DOL, EA, PK | EA |
| 10 | 7451413 | Asphaltic Concrete Pavement | EA, TON | TON |
| 11 | 34072 | Rescue Equipment and Supplies | DOL, EA, KIT, LOT | EA |
| 12 | 4759903 | Laboratory Supplies | BOX, BTL, CASE, DOL, EA, KIT, PK, PKG | EA |
| 13 | 20454 | Microcomputers, Laptop, and Notebook | EA, UNIT | EA |
| 14 | 20710 | Computer Accessories and Supplies | EA | EA |
| 15 | 28586 | Transformers, Power Distribution | EA | EA |
| 16 | 17513 | Chemicals, Laboratory | BOX, CASE, DOL, EA, GAL, LOT, PK | EA |
| 17 | 20092 | Work Clothes | EA | EA |
| 18 | 43042 | Laboratory Gases | CYL, DEWR, DOL, EA, TON | CYL |
| 19 | 8857848 | LIME, QUICK | DOL, TON | TON |
| 20 | 20464 | Network Components | EA, UNIT | EA |

After transform, each priceable top commodity has one series on its
standard unit.

## Conversion limits

- E10, E85, and diesel have no priceable units. Every row is lump-sum, so
  they stay out of transform prices and scoring.
- Commodities outside this top-commodity map keep their original units.
- Unknown source units with no conversion stay on their original unit.
- Fabricated pack, sack, roll, yard, density, and leftover factors are
  placeholders for this local ETL.
