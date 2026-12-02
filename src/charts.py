"""Static diagnostic charts for the Shop-Floor MIS & OEE Pipeline."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


def generate_mis_charts(tables: dict[str, pd.DataFrame], output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []

    # 1. Machine OEE Leaderboard vs World-Class 85% benchmark
    lb = tables["machine_leaderboard"].sort_values("oee", ascending=True)
    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    colors = ["#C0392B" if v < 0.72 else ("#D68910" if v < 0.78 else "#1B365D") for v in lb["oee"]]
    ax.barh(lb["machine_id"] + " (" + lb["line_type"].str[:3] + ")", lb["oee"] * 100, color=colors)
    ax.axvline(85.0, color="#1E8449", linestyle="--", linewidth=1.4, label="World-Class OEE (85%)")
    ax.set_xlabel("180-Day OEE (%)")
    ax.set_title("Machine OEE Leaderboard vs. World-Class Benchmark")
    ax.set_xlim(0, 95)
    ax.legend()
    ax.grid(axis="x", linestyle="--", alpha=0.35)
    fig.tight_layout()
    p1 = output_dir / "machine_oee_leaderboard.png"
    fig.savefig(p1, dpi=150)
    plt.close(fig)
    saved.append(p1)

    # 2. Downtime Reason Pareto
    pareto = tables["downtime_pareto"]
    fig, ax1 = plt.subplots(figsize=(10, 4.8))
    ax1.bar(pareto["reason_code"], pareto["total_downtime_hrs"], color="#2B5B84", alpha=0.88)
    ax1.set_ylabel("Cumulative Downtime (Hours)")
    ax1.tick_params(axis="x", rotation=32)
    ax2 = ax1.twinx()
    ax2.plot(
        pareto["reason_code"],
        pareto["cumulative_share"] * 100,
        color="#C0392B",
        marker="o",
        linewidth=2.0,
    )
    ax2.axhline(80.0, color="#64748B", linestyle=":", linewidth=1.0)
    ax2.set_ylim(0, 108)
    ax2.set_ylabel("Cumulative Share (%)")
    ax1.set_title("Plant Unplanned & Changeover Downtime Pareto (180 Days)")
    ax1.grid(axis="y", linestyle="--", alpha=0.35)
    fig.tight_layout()
    p2 = output_dir / "downtime_pareto.png"
    fig.savefig(p2, dpi=150)
    plt.close(fig)
    saved.append(p2)

    # 3. Plant-wide 7-day rolling OEE trend by line type
    daily = tables["daily_machine_oee"]
    line_trend = (
        daily.groupby(["shift_date", "line_type"], as_index=False)["rolling_7d_oee"]
        .mean()
        .sort_values("shift_date")
    )
    fig, ax = plt.subplots(figsize=(10.5, 4.4))
    for lt, grp in line_trend.groupby("line_type"):
        ax.plot(pd.to_datetime(grp["shift_date"]), grp["rolling_7d_oee"] * 100, label=lt, linewidth=1.9)
    ax.axhline(85.0, color="#1E8449", linestyle="--", linewidth=1.0, label="World-Class 85%")
    ax.set_ylabel("7-Day Rolling OEE (%)")
    ax.set_title("Rolling 7-Day Plant OEE Trend by Line Type")
    ax.legend()
    ax.grid(linestyle="--", alpha=0.35)
    fig.tight_layout()
    p3 = output_dir / "rolling_7d_oee_trend.png"
    fig.savefig(p3, dpi=150)
    plt.close(fig)
    saved.append(p3)

    return saved
