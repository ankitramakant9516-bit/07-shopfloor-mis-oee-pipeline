"""Headless CLI runner for the Shop-Floor MIS & Production Overhead ETL Pipeline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from data.generate_raw_logs import RAW_DIR, generate_raw_shopfloor_logs
from src.analytics import detect_operational_anomalies, run_oee_queries, summarize_plant_mis
from src.charts import generate_mis_charts
from src.etl import DEFAULT_DB_PATH, run_shopfloor_etl

OUTPUT_DIR = Path(__file__).resolve().parent / "outputs"


def run_pipeline(rebuild_raw: bool = False) -> dict:
    if rebuild_raw or not (RAW_DIR / "shift_production_logs.csv").exists():
        generate_raw_shopfloor_logs(output_dir=RAW_DIR)

    etl_audit = run_shopfloor_etl(raw_dir=RAW_DIR, db_path=DEFAULT_DB_PATH)
    tables = run_oee_queries(db_path=DEFAULT_DB_PATH)
    anomalies = detect_operational_anomalies(tables["daily_machine_oee"])
    summary = summarize_plant_mis(tables, anomalies, etl_audit)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        df.to_csv(OUTPUT_DIR / f"{name}.csv", index=False)
    anomalies.to_csv(OUTPUT_DIR / "operational_anomalies.csv", index=False)
    (OUTPUT_DIR / "plant_mis_summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    charts = generate_mis_charts(tables, OUTPUT_DIR)

    print("=== Shop-Floor MIS & Production Overhead ETL Summary ===")
    print(
        f"ETL Clean Shifts           : {summary['clean_machine_shifts']:,} "
        f"(Dups dropped: {summary['etl_duplicates_removed']}, "
        f"Quarantined: {summary['etl_quarantined_rows']}, "
        f"Imputed kWh: {summary['etl_imputed_kwh_rows']})"
    )
    print(f"Plant Average OEE          : {summary['plant_avg_oee'] * 100:.2f}%")
    print(
        f"  Avail / Perf / Quality   : {summary['plant_avg_availability'] * 100:.2f}% / "
        f"{summary['plant_avg_performance'] * 100:.2f}% / "
        f"{summary['plant_avg_quality'] * 100:.2f}%"
    )
    print(
        f"Good Units / Scrap Rate    : {summary['total_good_units']:,} / "
        f"{summary['plant_scrap_rate'] * 100:.2f}%"
    )
    print(f"Total Downtime             : {summary['total_downtime_hrs']:,.1f} hrs")
    print(
        f"Total Overhead / Per Unit  : INR {summary['total_overhead_inr']:,.2f} / "
        f"INR {summary['blended_overhead_per_good_unit_inr']:.2f} per good unit"
    )
    print(
        f"Best / Worst Machine OEE   : {summary['best_machine']} ({summary['best_machine_oee'] * 100:.2f}%) | "
        f"{summary['worst_machine']} ({summary['worst_machine_oee'] * 100:.2f}%)"
    )
    print(
        f"Shift-A vs Shift-C OEE     : {summary['shift_a_oee'] * 100:.2f}% vs "
        f"{summary['shift_c_oee'] * 100:.2f}% (Gap: {summary['night_shift_oee_gap_pp']:.2f} pp)"
    )
    print(
        f"Top Downtime Driver        : {summary['top_downtime_reason']} "
        f"({summary['top_downtime_hrs']:.1f} hrs; Top-3 share: {summary['top_3_downtime_share'] * 100:.1f}%)"
    )
    print(f"Operational Anomalies      : {summary['anomaly_count']} flagged machine-days")
    print(f"Charts Saved               : {len(charts)} figures under {OUTPUT_DIR}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run shop-floor MIS ETL & OEE pipeline.")
    parser.add_argument("--rebuild", action="store_true", help="Regenerate raw shop-floor logs.")
    args = parser.parse_args()
    run_pipeline(rebuild_raw=args.rebuild)


if __name__ == "__main__":
    main()
