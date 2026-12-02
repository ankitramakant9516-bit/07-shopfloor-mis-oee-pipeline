# Shop-Floor MIS & Production Overhead ETL Pipeline

End-to-end manufacturing shop-floor ETL pipeline and SQLite Management Information System (MIS) tracking **Overall Equipment Effectiveness (OEE)**, rolling 7-day machine performance, downtime Pareto drivers, shift-level execution gaps, utility/labor/fixed overhead cost per good unit, and robust statistical operational anomalies across **8 production lines over 180 days (3 shifts/day)**.

## Problem Context

Discrete manufacturing plants running injection-moulding presses and CNC centers routinely collect fragmented CSV shift handovers, PLC downtime tickets, QC scrap registers, and power-meter logs. Raw logs suffer from duplicate shift entries, inconsistent machine naming, dropped meter readings, and bad manual entries that corrupt spreadsheet OEE reporting. This repository replaces ad-hoc spreadsheets with a reproducible ETL + SQL warehouse + live MIS dashboard.

## Data Architecture & Synthetic Shop-Floor Logs

Raw operational CSVs under `data/raw_logs/` are generated deterministically (`seed=42`, `data/generate_raw_logs.py`) across **180 days** (`2025-10-01` to `2026-03-29`), **3 shifts** (`Shift-A`, `Shift-B`, `Shift-C`), and **8 machines** (`IMM-01`..`IMM-04` Injection Moulding Presses and `CNC-01`..`CNC-04` Machining Centers):

- `machine_master.csv`: rated kW, ideal cycle time (sec/unit), hourly fixed depreciation overhead, standard crew size
- `shift_production_logs.csv`: 4,387 raw rows including 64 duplicate handovers, 85 whitespace/casing key defects, and 3 corrupt entries
- `downtime_events.csv`: 5,563 timestamped downtime events across 9 failure/setup reason codes
- `scrap_rework_logs.csv`: 4,322 QC defect logs including 2 invalid entries
- `utility_labor_overhead.csv`: 4,320 power/labor/consumables logs including 52 dropped kWh meter readings

> Note: All raw logs are deterministic synthetic shop-floor records modeled on industrial injection-moulding and CNC machining operations.

### ETL Pipeline (`src/etl.py`) -> `data/shopfloor_mis.db`
1. **Canonicalization:** Normalizes `machine_id` and `shift_id` casing/whitespace.
2. **Validation & Quarantine (before deduplication):** Routes negative quantities, zero planned-time rows, and unknown machine IDs to `etl_quarantine_log` so corrupt data is never silently discarded.
3. **Deduplication:** Removes duplicate shift-handover keys on `(shift_date, shift_id, machine_id)`.
4. **Imputation:** Backfills missing power-meter kWh readings using per-machine median consumption.
5. **Warehouse Load:** Populates normalized star-schema tables (`dim_machine`, `fact_shift_production`, `fact_downtime`, `fact_scrap`, `fact_overhead`, `etl_quarantine_log`, `etl_run_audit`).

## OEE & Overhead SQL Methodology (`sql/oee_and_overheads.sql`)

All plant KPIs are computed directly in SQLite via CTEs and window functions (`AVG() OVER (... ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)`, `RANK() OVER`, `SUM() OVER`, `LAG`):

$$\text{Availability} = \frac{\text{Run Time}}{\text{Planned Run Time}}, \quad \text{Performance} = \min\!\left(1,\;\frac{\text{Ideal Cycle Time} \times \text{Total Units}}{\text{Run Time}}\right), \quad \text{Quality} = \frac{\text{Good Units}}{\text{Total Units}}$$

$$\text{OEE} = \text{Availability} \times \text{Performance} \times \text{Quality}$$

$$\text{Overhead per Good Unit} = \frac{\text{Power Cost} + \text{Direct Labor} + \text{Fixed Machine Depr.} + \text{Consumables}}{\text{Good Units}}$$

Operational anomalies (`src/analytics.py`) flag machine-days where daily OEE drops below `-2.6` robust MAD-scaled z-scores or unit overhead spikes above `+2.6` robust z-scores relative to each machine's 180-day baseline.

## Verified Plant MIS Findings (180-Day Run)

Computed directly by `python main.py`:

| Metric | Value |
| --- | --- |
| Clean Machine-Shifts Loaded | 4,320 (64 duplicates dropped, 5 corrupt rows quarantined, 52 kWh imputed) |
| Plant Average OEE | **77.77%** (World-Class benchmark: 85.0%) |
| OEE Decomposition (Avail / Perf / Qual) | 89.31% / 89.19% / 97.52% |
| Total Good Units / Scrap Rate | 1,835,056 units / 2.46% scrap (46,256 scrapped units) |
| Cumulative Plant Downtime | 3,464.3 hours |
| Total Production Overhead | INR 73,098,911.06 (INR 7.31 Cr) |
| Blended Overhead per Good Unit | INR 39.83 / unit |
| Shift-A (Day) vs. Shift-C (Night) OEE | **80.43% vs. 74.54%** (**5.89 pp** night-shift execution gap) |
| Flagged Operational Anomalies | 38 machine-days (including all 5 injected multi-shift breakdowns) |

### Machine OEE Leaderboard (180 Days)

| Rank | Machine | Line Type | Availability | Performance | Quality | OEE | Downtime (hrs) | Overhead / Good Unit (INR) |
| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | `CNC-01` Haas VF-3 VMC | CNC Machining | 92.16% | 92.09% | 98.46% | **83.56%** | 317.4 | 40.34 |
| 2 | `IMM-01` Ferromatik 250T | Injection Moulding | 91.73% | 91.15% | 98.00% | **81.94%** | 334.9 | 19.83 |
| 3 | `CNC-03` Mazak Turning Ctr | CNC Machining | 91.32% | 91.19% | 97.88% | **81.51%** | 351.6 | 24.37 |
| 4 | `CNC-02` DMG Mori 5-Axis | CNC Machining | 89.91% | 90.27% | 98.24% | **79.73%** | 408.6 | 72.93 |
| 5 | `IMM-02` Engel 350T | Injection Moulding | 89.88% | 88.98% | 97.56% | **78.02%** | 409.8 | 28.77 |
| 6 | `IMM-04` Haitian 650T | Injection Moulding | 89.35% | 88.10% | 97.24% | **76.54%** | 431.1 | 68.72 |
| 7 | `CNC-04` Makino Wire EDM | CNC Machining | 85.93% | 86.31% | 96.86% | **71.84%** | 569.8 | 77.01 |
| 8 | `IMM-03` Toshiba 450T | Injection Moulding | 84.17% | 85.42% | 95.95% | **68.99%** | 641.1 | 49.96 |

### Top Downtime Drivers (Pareto)

The top 3 drivers (`Mold Changeover`, `Tool Wear/Breakage`, `Material Starvation`) account for **42.98%** (1,489.1 hrs) of all plant downtime:

| Rank | Reason Code | Events | Downtime (hrs) | Share | Cumulative Share |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Mold Changeover | 808 | 533.1 | 15.39% | 15.39% |
| 2 | Tool Wear/Breakage | 857 | 496.7 | 14.34% | 29.73% |
| 3 | Material Starvation | 774 | 459.3 | 13.26% | 42.98% |
| 4 | Fixture Setup | 664 | 406.8 | 11.74% | 54.73% |
| 5 | Hydraulic Leak | 573 | 370.5 | 10.70% | 65.42% |

## Repository Structure

```text
07-shopfloor-mis-oee-pipeline/
├── data/
│   ├── generate_raw_logs.py      # 180-day raw CSV generator with injected ETL defects
│   ├── raw_logs/                 # 5 raw operational CSV extracts
│   └── shopfloor_mis.db          # Cleaned SQLite star-schema warehouse
├── sql/
│   └── oee_and_overheads.sql     # Daily OEE, 7d rolling trend, Pareto, shift & overhead SQL
├── src/
│   ├── etl.py                    # Validation, quarantine, deduplication, imputation, load
│   ├── analytics.py              # SQL query runner & MAD-based anomaly detection
│   └── charts.py                 # Static matplotlib MIS figures
├── tests/
│   └── test_pipeline.py          # ETL audit, OEE identity, Pareto, and anomaly tests
├── outputs/                      # Exported CSV tables, JSON summary, PNG figures
├── main.py                       # Headless ETL + MIS CLI runner
├── app.py                        # Streamlit live plant MIS dashboard
├── pyproject.toml
└── requirements.txt
```

## Quickstart

```bash
pip install -r requirements.txt

# 1. Execute ETL pipeline, OEE analytics, anomaly detection, and chart export
python main.py

# 2. Launch Streamlit live plant MIS dashboard
streamlit run app.py

# 3. Run automated verification suite
pytest -q
```

## Author

Ankit Prajapati (`ankitramakant9516-bit`) - M.Tech, IIT Kanpur.
