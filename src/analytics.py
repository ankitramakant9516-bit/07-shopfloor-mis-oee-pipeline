"""SQL OEE analytics runner and statistical operational anomaly detector."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SQL_PATH = PROJECT_ROOT / "sql" / "oee_and_overheads.sql"


def parse_named_queries(sql_path: Path = DEFAULT_SQL_PATH) -> dict[str, str]:
    queries: dict[str, list[str]] = {}
    current_name: str | None = None
    for line in sql_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("-- @name:"):
            current_name = stripped.split(":", 1)[1].strip()
            queries[current_name] = []
        elif current_name is not None:
            queries[current_name].append(line)
    return {k: "\n".join(v).strip() for k, v in queries.items() if v}


def run_oee_queries(db_path: Path, sql_path: Path = DEFAULT_SQL_PATH) -> dict[str, pd.DataFrame]:
    queries = parse_named_queries(sql_path)
    with sqlite3.connect(db_path) as conn:
        return {name: pd.read_sql_query(sql, conn) for name, sql in queries.items()}


def detect_operational_anomalies(
    daily_oee: pd.DataFrame,
    z_threshold: float = 2.6,
) -> pd.DataFrame:
    """Flag severe machine-day OEE drops or unit-overhead spikes via per-machine robust z-score."""
    df = daily_oee.copy()
    records = []

    for machine_id, grp in df.groupby("machine_id", sort=False):
        oee_med = float(grp["oee"].median())
        oee_mad = float(np.median(np.abs(grp["oee"] - oee_med)))
        oee_sigma = max(0.015, 1.4826 * oee_mad)

        ovr_med = float(grp["overhead_per_good_unit_inr"].median())
        ovr_mad = float(np.median(np.abs(grp["overhead_per_good_unit_inr"] - ovr_med)))
        ovr_sigma = max(1.0, 1.4826 * ovr_mad)

        for row in grp.itertuples(index=False):
            oee_z = (row.oee - oee_med) / oee_sigma
            ovr_z = (row.overhead_per_good_unit_inr - ovr_med) / ovr_sigma
            flags = []
            if oee_z <= -z_threshold:
                flags.append("OEE_DROP")
            if ovr_z >= z_threshold:
                flags.append("UNIT_OVERHEAD_SPIKE")
            if flags:
                records.append(
                    {
                        "shift_date": row.shift_date,
                        "machine_id": machine_id,
                        "machine_name": row.machine_name,
                        "line_type": row.line_type,
                        "oee": row.oee,
                        "machine_median_oee": round(oee_med, 4),
                        "oee_robust_z": round(oee_z, 2),
                        "downtime_min": row.downtime_min,
                        "overhead_per_good_unit_inr": row.overhead_per_good_unit_inr,
                        "ovr_robust_z": round(ovr_z, 2),
                        "anomaly_type": " + ".join(flags),
                    }
                )

    out = pd.DataFrame(records)
    if not out.empty:
        out = out.sort_values("oee_robust_z", ascending=True).reset_index(drop=True)
    return out


def summarize_plant_mis(
    tables: dict[str, pd.DataFrame],
    anomalies: pd.DataFrame,
    etl_audit: dict[str, Any],
) -> dict[str, Any]:
    lb = tables["machine_leaderboard"]
    shifts = tables["shift_oee_summary"]
    pareto = tables["downtime_pareto"]
    monthly = tables["monthly_overhead_trend"]

    best_machine = lb.iloc[0]
    worst_machine = lb.iloc[-1]
    shift_a = shifts[shifts["shift_id"] == "Shift-A"].iloc[0]
    shift_c = shifts[shifts["shift_id"] == "Shift-C"].iloc[0]
    top_dt = pareto.iloc[0]

    total_overhead = float(lb["total_overhead_inr"].sum())
    total_good = int(lb["total_good_units"].sum())
    total_scrap = int(lb["total_scrap_units"].sum())

    return {
        "machines_tracked": int(len(lb)),
        "days_covered": int(tables["daily_machine_oee"]["shift_date"].nunique()),
        "clean_machine_shifts": int(etl_audit["clean_production_rows"]),
        "etl_duplicates_removed": int(etl_audit["duplicates_removed"]),
        "etl_quarantined_rows": int(etl_audit["quarantined_rows"]),
        "etl_imputed_kwh_rows": int(etl_audit["imputed_kwh_rows"]),
        "plant_avg_oee": round(float(lb["oee"].mean()), 4),
        "plant_avg_availability": round(float(lb["availability"].mean()), 4),
        "plant_avg_performance": round(float(lb["performance"].mean()), 4),
        "plant_avg_quality": round(float(lb["quality"].mean()), 4),
        "total_good_units": total_good,
        "total_scrap_units": total_scrap,
        "plant_scrap_rate": round(total_scrap / max(1, total_good + total_scrap), 4),
        "total_downtime_hrs": round(float(lb["total_downtime_hrs"].sum()), 1),
        "total_overhead_inr": round(total_overhead, 2),
        "blended_overhead_per_good_unit_inr": round(total_overhead / max(1, total_good), 2),
        "best_machine": f"{best_machine['machine_id']} ({best_machine['machine_name']})",
        "best_machine_oee": float(best_machine["oee"]),
        "worst_machine": f"{worst_machine['machine_id']} ({worst_machine['machine_name']})",
        "worst_machine_oee": float(worst_machine["oee"]),
        "shift_a_oee": float(shift_a["oee"]),
        "shift_c_oee": float(shift_c["oee"]),
        "night_shift_oee_gap_pp": round((float(shift_a["oee"]) - float(shift_c["oee"])) * 100.0, 2),
        "top_downtime_reason": str(top_dt["reason_code"]),
        "top_downtime_hrs": float(top_dt["total_downtime_hrs"]),
        "top_3_downtime_share": round(float(pareto.head(3)["downtime_share"].sum()), 4),
        "anomaly_count": int(len(anomalies)),
        "latest_month_overhead_per_unit_inr": float(monthly["overhead_per_good_unit_inr"].iloc[-1]),
    }
