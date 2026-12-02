"""Deterministic 180-day raw shop-floor log generator with realistic ETL data defects."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

RAW_DIR = Path(__file__).resolve().parent / "raw_logs"

# (machine_id, machine_name, line_type, ideal_cycle_sec, rated_kw, fixed_ovr_per_hr, crew_size, base_dt_mean, base_perf, base_scrap)
MACHINES = [
    ("IMM-01", "Ferromatik 250T Press", "Injection Moulding", 28.0, 42.0, 920.0, 2, 34.0, 0.93, 0.018),
    ("IMM-02", "Engel 350T Press", "Injection Moulding", 34.0, 56.0, 1180.0, 2, 40.0, 0.91, 0.022),
    ("IMM-03", "Toshiba 450T Press", "Injection Moulding", 42.0, 74.0, 1450.0, 3, 68.0, 0.87, 0.036),
    ("IMM-04", "Haitian 650T Press", "Injection Moulding", 54.0, 98.0, 1850.0, 3, 46.0, 0.90, 0.025),
    ("CNC-01", "Haas VF-3 VMC", "CNC Machining", 75.0, 24.0, 1050.0, 1, 32.0, 0.94, 0.014),
    ("CNC-02", "DMG Mori 5-Axis VMC", "CNC Machining", 95.0, 31.0, 1620.0, 1, 38.0, 0.92, 0.016),
    ("CNC-03", "Mazak CNC Turning Ctr", "CNC Machining", 48.0, 21.0, 880.0, 1, 35.0, 0.93, 0.019),
    ("CNC-04", "Makino Wire EDM", "CNC Machining", 110.0, 18.0, 1340.0, 1, 58.0, 0.88, 0.028),
]

SHIFTS = [
    ("Shift-A", 1.00, 1.00, 1.00, 245.0),  # (id, dt_mult, perf_mult, scrap_mult, labor_rate_inr_hr)
    ("Shift-B", 1.08, 0.985, 1.08, 255.0),
    ("Shift-C", 1.24, 0.955, 1.28, 285.0),
]

DT_REASONS_IMM = [
    ("Mold Changeover", 0.30),
    ("Hydraulic Leak", 0.22),
    ("Nozzle Clog", 0.16),
    ("Material Starvation", 0.14),
    ("Preventive Maint", 0.10),
    ("Power Dip", 0.08),
]

DT_REASONS_CNC = [
    ("Tool Wear/Breakage", 0.32),
    ("Fixture Setup", 0.24),
    ("Coolant/Chip Jam", 0.16),
    ("Material Starvation", 0.12),
    ("Preventive Maint", 0.10),
    ("Power Dip", 0.06),
]

DEFECT_CODES = ["Flash/Burr", "Short Shot", "Dimensional OOT", "Surface Sink", "Tool Chatter"]


def generate_raw_shopfloor_logs(seed: int = 42, output_dir: Path = RAW_DIR) -> Path:
    rng = np.random.default_rng(seed)
    output_dir.mkdir(parents=True, exist_ok=True)

    machine_df = pd.DataFrame(
        [m[:7] for m in MACHINES],
        columns=[
            "machine_id",
            "machine_name",
            "line_type",
            "ideal_cycle_sec",
            "rated_kw",
            "fixed_overhead_inr_hr",
            "std_crew_size",
        ],
    )

    dates = pd.date_range("2025-10-01", periods=180, freq="D")
    planned_shift_min = 450.0  # 8h shift minus 30 min scheduled meal/handover break

    # Inject a small deterministic set of severe plant disruption days for anomaly validation
    major_incidents = {
        ("2025-11-14", "IMM-03"): ("Hydraulic Leak", 195.0),
        ("2025-12-09", "CNC-04"): ("Tool Wear/Breakage", 185.0),
        ("2026-01-19", "IMM-02"): ("Mold Changeover", 175.0),
        ("2026-02-11", "IMM-04"): ("Power Dip", 180.0),
        ("2026-03-04", "CNC-02"): ("Fixture Setup", 170.0),
    }

    prod_rows = []
    dt_rows = []
    scrap_rows = []
    ovr_rows = []
    event_counter = 1

    for dt_ts in dates:
        day_str = dt_ts.strftime("%Y-%m-%d")
        month_num = dt_ts.month
        # Peak industrial electricity tariff slightly higher during winter/spring demand months
        tariff = round(8.6 + (0.45 if month_num in (11, 12, 1) else 0.0) + float(rng.normal(0, 0.12)), 2)

        for m in MACHINES:
            m_id, _, line_type, ideal_sec, rated_kw, _, crew, base_dt, base_perf, base_scrap = m
            reasons, probs = zip(*(DT_REASONS_IMM if line_type == "Injection Moulding" else DT_REASONS_CNC))

            for sh_id, dt_mult, perf_mult, scrap_mult, labor_rate in SHIFTS:
                # 1 to 2 downtime events per shift
                n_events = int(rng.choice([1, 1, 2], p=[0.45, 0.25, 0.30]))
                shift_dt = 0.0
                for _ in range(n_events):
                    reason = str(rng.choice(reasons, p=probs))
                    dur = round(float(rng.gamma(shape=2.0, scale=(base_dt * dt_mult / n_events) / 2.0)), 1)
                    dur = min(140.0, max(4.0, dur))
                    shift_dt += dur
                    dt_rows.append(
                        {
                            "event_id": f"DT-{event_counter:06d}",
                            "shift_date": day_str,
                            "shift_id": sh_id,
                            "machine_id": m_id,
                            "reason_code": reason,
                            "downtime_min": dur,
                        }
                    )
                    event_counter += 1

                if (day_str, m_id) in major_incidents and sh_id in ("Shift-B", "Shift-C"):
                    inc_reason, inc_dur = major_incidents[(day_str, m_id)]
                    spill_dur = inc_dur if sh_id == "Shift-B" else round(inc_dur * 0.85, 1)
                    shift_dt += spill_dur
                    dt_rows.append(
                        {
                            "event_id": f"DT-{event_counter:06d}",
                            "shift_date": day_str,
                            "shift_id": sh_id,
                            "machine_id": m_id,
                            "reason_code": inc_reason,
                            "downtime_min": spill_dur,
                        }
                    )
                    event_counter += 1

                shift_dt = min(planned_shift_min - 20.0, shift_dt)
                run_min = max(20.0, planned_shift_min - shift_dt)

                perf_ratio = float(np.clip(rng.normal(base_perf * perf_mult, 0.025), 0.72, 0.995))
                theoretical_units = (run_min * 60.0) / ideal_sec
                actual_units = max(1, int(round(theoretical_units * perf_ratio)))

                scrap_prob = float(np.clip(rng.normal(base_scrap * scrap_mult, base_scrap * 0.30), 0.002, 0.14))
                scrap_units = min(actual_units - 1, int(round(actual_units * scrap_prob)))
                rework_units = int(round(scrap_units * float(rng.uniform(0.25, 0.65))))

                # Power scales with active run time + idle standby load (22% rated power during downtime)
                load_factor = float(rng.uniform(0.76, 0.88))
                kwh = round(
                    rated_kw * load_factor * (run_min / 60.0)
                    + rated_kw * 0.22 * (shift_dt / 60.0),
                    2,
                )
                labor_hrs = round(crew * 8.0 * float(rng.uniform(0.96, 1.06)), 2)
                consumable_cost = round(actual_units * float(rng.uniform(1.8, 4.2)), 2)

                prod_rows.append(
                    {
                        "shift_date": day_str,
                        "shift_id": sh_id,
                        "machine_id": m_id,
                        "planned_run_min": planned_shift_min,
                        "actual_units_produced": actual_units,
                        "operator_team": f"Team-{sh_id[-1]}{m_id[-1]}",
                    }
                )
                if scrap_units > 0 or rework_units > 0:
                    scrap_rows.append(
                        {
                            "shift_date": day_str,
                            "shift_id": sh_id,
                            "machine_id": m_id,
                            "defect_code": str(rng.choice(DEFECT_CODES)),
                            "scrap_units": scrap_units,
                            "rework_units": rework_units,
                        }
                    )
                ovr_rows.append(
                    {
                        "shift_date": day_str,
                        "shift_id": sh_id,
                        "machine_id": m_id,
                        "kwh_consumed": kwh,
                        "tariff_inr_per_kwh": tariff,
                        "labor_hours": labor_hrs,
                        "labor_rate_inr": labor_rate,
                        "consumable_cost_inr": consumable_cost,
                    }
                )

    prod_df = pd.DataFrame(prod_rows)
    dt_df = pd.DataFrame(dt_rows)
    scrap_df = pd.DataFrame(scrap_rows)
    ovr_df = pd.DataFrame(ovr_rows)

    # Inject realistic raw shop-floor data defects for the ETL pipeline to clean & quarantine
    # 1. Mixed casing / whitespace on ~2% of shift production keys
    messy_idx = rng.choice(prod_df.index, size=85, replace=False)
    prod_df.loc[messy_idx, "machine_id"] = " " + prod_df.loc[messy_idx, "machine_id"].str.lower() + " "
    prod_df.loc[messy_idx[:40], "shift_id"] = prod_df.loc[messy_idx[:40], "shift_id"].str.lower()

    # 2. ~1.5% duplicate handover rows in production logs
    dup_sample = prod_df.sample(n=64, random_state=seed)
    prod_df = pd.concat([prod_df, dup_sample], ignore_index=True)

    # 3. Corrupt production & scrap rows to be quarantined (negative units / unknown machine / scrap > produced)
    bad_prod = pd.DataFrame(
        [
            {"shift_date": "2025-11-02", "shift_id": "Shift-A", "machine_id": "IMM-99", "planned_run_min": 450.0, "actual_units_produced": 520, "operator_team": "Team-X"},
            {"shift_date": "2025-12-15", "shift_id": "Shift-C", "machine_id": "CNC-01", "planned_run_min": 450.0, "actual_units_produced": -45, "operator_team": "Team-C1"},
            {"shift_date": "2026-01-22", "shift_id": "Shift-B", "machine_id": "IMM-02", "planned_run_min": 0.0, "actual_units_produced": 410, "operator_team": "Team-B2"},
        ]
    )
    prod_df = pd.concat([prod_df, bad_prod], ignore_index=True)

    bad_scrap = pd.DataFrame(
        [
            {"shift_date": "2025-10-18", "shift_id": "Shift-A", "machine_id": "IMM-01", "defect_code": "Flash/Burr", "scrap_units": -8, "rework_units": 2},
            {"shift_date": "2026-02-05", "shift_id": "Shift-B", "machine_id": "CNC-99", "defect_code": "Tool Chatter", "scrap_units": 12, "rework_units": 4},
        ]
    )
    scrap_df = pd.concat([scrap_df, bad_scrap], ignore_index=True)

    # 4. ~1.2% missing power meter readings in utility overhead table (imputed in ETL)
    missing_kwh_idx = rng.choice(ovr_df.index, size=52, replace=False)
    ovr_df.loc[missing_kwh_idx, "kwh_consumed"] = np.nan

    machine_df.to_csv(output_dir / "machine_master.csv", index=False)
    prod_df.to_csv(output_dir / "shift_production_logs.csv", index=False)
    dt_df.to_csv(output_dir / "downtime_events.csv", index=False)
    scrap_df.to_csv(output_dir / "scrap_rework_logs.csv", index=False)
    ovr_df.to_csv(output_dir / "utility_labor_overhead.csv", index=False)

    return output_dir


if __name__ == "__main__":
    out = generate_raw_shopfloor_logs()
    print(f"Generated 180-day raw shop-floor logs under {out}")
