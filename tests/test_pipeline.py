"""Unit and integration tests for the Shop-Floor MIS & OEE ETL Pipeline."""

from __future__ import annotations

import sqlite3

import pandas as pd
import pytest

from data.generate_raw_logs import generate_raw_shopfloor_logs
from src.analytics import detect_operational_anomalies, run_oee_queries, summarize_plant_mis
from src.etl import run_shopfloor_etl


@pytest.fixture(scope="module")
def mis_fixture(tmp_path_factory: pytest.TempPathFactory):
    base = tmp_path_factory.mktemp("shopfloor")
    raw_dir = generate_raw_shopfloor_logs(seed=42, output_dir=base / "raw_logs")
    db_path = base / "shopfloor_mis.db"
    etl_audit = run_shopfloor_etl(raw_dir=raw_dir, db_path=db_path)
    tables = run_oee_queries(db_path=db_path)
    anomalies = detect_operational_anomalies(tables["daily_machine_oee"])
    summary = summarize_plant_mis(tables, anomalies, etl_audit)
    return db_path, etl_audit, tables, anomalies, summary


def test_etl_cleans_duplicates_imputes_and_quarantines(mis_fixture) -> None:
    db_path, etl_audit, _, _, _ = mis_fixture
    assert etl_audit["clean_production_rows"] == 180 * 8 * 3
    assert etl_audit["duplicates_removed"] == 64
    assert etl_audit["quarantined_rows"] == 5
    assert etl_audit["imputed_kwh_rows"] == 52

    with sqlite3.connect(db_path) as conn:
        null_kwh = conn.execute(
            "SELECT COUNT(*) FROM fact_overhead WHERE kwh_consumed IS NULL"
        ).fetchone()[0]
        assert null_kwh == 0


def test_oee_bounds_and_identity(mis_fixture) -> None:
    _, _, tables, _, _ = mis_fixture
    daily = tables["daily_machine_oee"]
    assert len(daily) == 180 * 8
    for col in ("availability", "performance", "quality", "oee", "rolling_7d_oee"):
        assert (daily[col] >= 0.0).all()
        assert (daily[col] <= 1.0).all()

    recomputed = (daily["availability"] * daily["performance"] * daily["quality"]).round(4)
    pd.testing.assert_series_equal(daily["oee"], recomputed, check_names=False)


def test_pareto_and_shift_gap(mis_fixture) -> None:
    _, _, tables, _, summary = mis_fixture
    pareto = tables["downtime_pareto"]
    assert pareto["cumulative_share"].iloc[-1] == pytest.approx(1.0, abs=1e-3)
    assert pareto["downtime_share"].sum() == pytest.approx(1.0, abs=1e-3)
    assert summary["shift_a_oee"] > summary["shift_c_oee"]


def test_anomaly_detector_catches_injected_breakdowns(mis_fixture) -> None:
    _, _, _, anomalies, _ = mis_fixture
    assert len(anomalies) >= 5
    flagged_pairs = set(zip(anomalies["shift_date"], anomalies["machine_id"]))
    assert ("2025-11-14", "IMM-03") in flagged_pairs
    assert ("2025-12-09", "CNC-04") in flagged_pairs
