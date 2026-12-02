"""Shop-floor raw CSV ETL pipeline into a normalized SQLite MIS warehouse."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAW_DIR = PROJECT_ROOT / "data" / "raw_logs"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "shopfloor_mis.db"

VALID_SHIFTS = {"SHIFT-A": "Shift-A", "SHIFT-B": "Shift-B", "SHIFT-C": "Shift-C"}


def _clean_machine_id(series: pd.Series) -> pd.Series:
    return series.astype(str).str.strip().str.upper()


def _clean_shift_id(series: pd.Series) -> pd.Series:
    return series.astype(str).str.strip().str.upper().map(VALID_SHIFTS)


def run_shopfloor_etl(
    raw_dir: Path = DEFAULT_RAW_DIR,
    db_path: Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    machines = pd.read_csv(raw_dir / "machine_master.csv")
    machines["machine_id"] = _clean_machine_id(machines["machine_id"])
    valid_machines = set(machines["machine_id"])

    quarantine_records: list[dict[str, Any]] = []

    def _quarantine(source: str, df_bad: pd.DataFrame, reason: str) -> None:
        for rec in df_bad.to_dict("records"):
            quarantine_records.append(
                {
                    "source_table": source,
                    "reason": reason,
                    "shift_date": str(rec.get("shift_date", "")),
                    "shift_id": str(rec.get("shift_id", "")),
                    "machine_id": str(rec.get("machine_id", "")),
                    "raw_payload": str(rec),
                }
            )

    # 1. Production shift logs: canonicalize, quarantine invalid rows first, then deduplicate valid handovers
    prod = pd.read_csv(raw_dir / "shift_production_logs.csv")
    raw_prod_rows = len(prod)
    prod["machine_id"] = _clean_machine_id(prod["machine_id"])
    prod["shift_id"] = _clean_shift_id(prod["shift_id"])
    prod["shift_date"] = pd.to_datetime(prod["shift_date"], errors="coerce").dt.strftime("%Y-%m-%d")

    bad_prod_mask = (
        ~prod["machine_id"].isin(valid_machines)
        | prod["shift_id"].isna()
        | prod["shift_date"].isna()
        | (prod["planned_run_min"] <= 0)
        | (prod["actual_units_produced"] < 0)
    )
    _quarantine("shift_production_logs", prod[bad_prod_mask], "invalid_key_or_negative_quantity")
    prod_valid = prod[~bad_prod_mask].copy()

    dups_removed = int(prod_valid.duplicated(subset=["shift_date", "shift_id", "machine_id"]).sum())
    prod_clean = prod_valid.drop_duplicates(
        subset=["shift_date", "shift_id", "machine_id"], keep="first"
    ).copy()
    valid_shift_keys = set(
        zip(prod_clean["shift_date"], prod_clean["shift_id"], prod_clean["machine_id"])
    )

    # 2. Downtime events
    dt = pd.read_csv(raw_dir / "downtime_events.csv")
    dt["machine_id"] = _clean_machine_id(dt["machine_id"])
    dt["shift_id"] = _clean_shift_id(dt["shift_id"])
    dt["shift_date"] = pd.to_datetime(dt["shift_date"], errors="coerce").dt.strftime("%Y-%m-%d")
    dt = dt.drop_duplicates(subset=["event_id"], keep="first")
    bad_dt = ~dt["machine_id"].isin(valid_machines) | dt["shift_id"].isna() | (dt["downtime_min"] < 0)
    _quarantine("downtime_events", dt[bad_dt], "invalid_machine_or_negative_downtime")
    dt_clean = dt[~bad_dt].copy()

    # 3. Scrap & rework logs
    scrap = pd.read_csv(raw_dir / "scrap_rework_logs.csv")
    scrap["machine_id"] = _clean_machine_id(scrap["machine_id"])
    scrap["shift_id"] = _clean_shift_id(scrap["shift_id"])
    scrap["shift_date"] = pd.to_datetime(scrap["shift_date"], errors="coerce").dt.strftime("%Y-%m-%d")
    bad_scrap = (
        ~scrap["machine_id"].isin(valid_machines)
        | scrap["shift_id"].isna()
        | (scrap["scrap_units"] < 0)
        | (scrap["rework_units"] < 0)
    )
    _quarantine("scrap_rework_logs", scrap[bad_scrap], "invalid_machine_or_negative_scrap")
    scrap_clean = scrap[~bad_scrap].copy()

    # 4. Utility & labor overhead: impute missing power meter readings using machine median
    ovr = pd.read_csv(raw_dir / "utility_labor_overhead.csv")
    ovr["machine_id"] = _clean_machine_id(ovr["machine_id"])
    ovr["shift_id"] = _clean_shift_id(ovr["shift_id"])
    ovr["shift_date"] = pd.to_datetime(ovr["shift_date"], errors="coerce").dt.strftime("%Y-%m-%d")
    ovr = ovr.drop_duplicates(subset=["shift_date", "shift_id", "machine_id"], keep="first")

    imputed_kwh_count = int(ovr["kwh_consumed"].isna().sum())
    machine_medians = ovr.groupby("machine_id")["kwh_consumed"].transform("median")
    ovr["kwh_consumed"] = ovr["kwh_consumed"].fillna(machine_medians).round(2)

    ovr_keys = list(zip(ovr["shift_date"], ovr["shift_id"], ovr["machine_id"]))
    valid_ovr_mask = pd.Series([k in valid_shift_keys for k in ovr_keys], index=ovr.index)
    ovr_clean = ovr[valid_ovr_mask].copy()

    quarantine_df = pd.DataFrame(
        quarantine_records,
        columns=["source_table", "reason", "shift_date", "shift_id", "machine_id", "raw_payload"],
    )

    audit_stats = {
        "run_timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "raw_production_rows": int(raw_prod_rows),
        "clean_production_rows": int(len(prod_clean)),
        "duplicates_removed": int(dups_removed),
        "quarantined_rows": int(len(quarantine_df)),
        "imputed_kwh_rows": int(imputed_kwh_count),
        "clean_downtime_events": int(len(dt_clean)),
        "clean_scrap_rows": int(len(scrap_clean)),
        "clean_overhead_rows": int(len(ovr_clean)),
    }

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE dim_machine (
                machine_id TEXT PRIMARY KEY,
                machine_name TEXT NOT NULL,
                line_type TEXT NOT NULL,
                ideal_cycle_sec REAL NOT NULL,
                rated_kw REAL NOT NULL,
                fixed_overhead_inr_hr REAL NOT NULL,
                std_crew_size INTEGER NOT NULL
            );
            CREATE TABLE fact_shift_production (
                shift_date TEXT NOT NULL,
                shift_id TEXT NOT NULL,
                machine_id TEXT NOT NULL,
                planned_run_min REAL NOT NULL,
                actual_units_produced INTEGER NOT NULL,
                operator_team TEXT NOT NULL,
                PRIMARY KEY (shift_date, shift_id, machine_id),
                FOREIGN KEY (machine_id) REFERENCES dim_machine(machine_id)
            );
            CREATE TABLE fact_downtime (
                event_id TEXT PRIMARY KEY,
                shift_date TEXT NOT NULL,
                shift_id TEXT NOT NULL,
                machine_id TEXT NOT NULL,
                reason_code TEXT NOT NULL,
                downtime_min REAL NOT NULL,
                FOREIGN KEY (machine_id) REFERENCES dim_machine(machine_id)
            );
            CREATE TABLE fact_scrap (
                shift_date TEXT NOT NULL,
                shift_id TEXT NOT NULL,
                machine_id TEXT NOT NULL,
                defect_code TEXT NOT NULL,
                scrap_units INTEGER NOT NULL,
                rework_units INTEGER NOT NULL,
                FOREIGN KEY (machine_id) REFERENCES dim_machine(machine_id)
            );
            CREATE TABLE fact_overhead (
                shift_date TEXT NOT NULL,
                shift_id TEXT NOT NULL,
                machine_id TEXT NOT NULL,
                kwh_consumed REAL NOT NULL,
                tariff_inr_per_kwh REAL NOT NULL,
                labor_hours REAL NOT NULL,
                labor_rate_inr REAL NOT NULL,
                consumable_cost_inr REAL NOT NULL,
                PRIMARY KEY (shift_date, shift_id, machine_id),
                FOREIGN KEY (machine_id) REFERENCES dim_machine(machine_id)
            );
            CREATE TABLE etl_quarantine_log (
                source_table TEXT,
                reason TEXT,
                shift_date TEXT,
                shift_id TEXT,
                machine_id TEXT,
                raw_payload TEXT
            );
            CREATE TABLE etl_run_audit (
                run_timestamp_utc TEXT,
                raw_production_rows INTEGER,
                clean_production_rows INTEGER,
                duplicates_removed INTEGER,
                quarantined_rows INTEGER,
                imputed_kwh_rows INTEGER,
                clean_downtime_events INTEGER,
                clean_scrap_rows INTEGER,
                clean_overhead_rows INTEGER
            );
            CREATE INDEX idx_prod_date ON fact_shift_production(shift_date);
            CREATE INDEX idx_dt_key ON fact_downtime(shift_date, shift_id, machine_id);
            CREATE INDEX idx_scrap_key ON fact_scrap(shift_date, shift_id, machine_id);
            """
        )
        machines.to_sql("dim_machine", conn, if_exists="append", index=False)
        prod_clean.to_sql("fact_shift_production", conn, if_exists="append", index=False)
        dt_clean.to_sql("fact_downtime", conn, if_exists="append", index=False)
        scrap_clean.to_sql("fact_scrap", conn, if_exists="append", index=False)
        ovr_clean.to_sql("fact_overhead", conn, if_exists="append", index=False)
        quarantine_df.to_sql("etl_quarantine_log", conn, if_exists="append", index=False)
        pd.DataFrame([audit_stats]).to_sql("etl_run_audit", conn, if_exists="append", index=False)

    return audit_stats
