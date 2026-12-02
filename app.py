"""Interactive Streamlit Live Plant MIS & OEE Monitoring Dashboard."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from data.generate_raw_logs import RAW_DIR, generate_raw_shopfloor_logs
from src.analytics import detect_operational_anomalies, run_oee_queries
from src.etl import DEFAULT_DB_PATH, run_shopfloor_etl

st.set_page_config(page_title="Shop-Floor MIS & OEE Plant Dashboard", layout="wide")


@st.cache_data(show_spinner=False)
def load_mis_warehouse():
    if not (RAW_DIR / "shift_production_logs.csv").exists():
        generate_raw_shopfloor_logs(output_dir=RAW_DIR)
    if not DEFAULT_DB_PATH.exists():
        run_shopfloor_etl(raw_dir=RAW_DIR, db_path=DEFAULT_DB_PATH)
    tables = run_oee_queries(db_path=DEFAULT_DB_PATH)
    anomalies = detect_operational_anomalies(tables["daily_machine_oee"])
    return tables, anomalies


tables, anomalies = load_mis_warehouse()
daily = tables["daily_machine_oee"]
leaderboard = tables["machine_leaderboard"]
shifts = tables["shift_oee_summary"]
pareto = tables["downtime_pareto"]
monthly_ovr = tables["monthly_overhead_trend"]

st.title("Shop-Floor MIS, OEE & Production Overhead Monitor")
st.caption("8 Production Lines (4 Injection Moulding Presses + 4 CNC Centers) | 180-Day 3-Shift Warehouse")

st.sidebar.header("Plant Filters")
line_types = sorted(daily["line_type"].unique().tolist())
selected_lines = st.sidebar.multiselect("Line Type", line_types, default=line_types)

avail_machines = sorted(daily[daily["line_type"].isin(selected_lines)]["machine_id"].unique().tolist())
selected_machines = st.sidebar.multiselect("Machines", avail_machines, default=avail_machines)

dates = sorted(daily["shift_date"].unique().tolist())
date_range = st.sidebar.select_slider("Date Window", options=dates, value=(dates[0], dates[-1]))

filt_daily = daily[
    daily["machine_id"].isin(selected_machines)
    & (daily["shift_date"] >= date_range[0])
    & (daily["shift_date"] <= date_range[1])
]

avg_oee = float(filt_daily["oee"].mean()) if len(filt_daily) else 0.0
avg_avail = float(filt_daily["availability"].mean()) if len(filt_daily) else 0.0
avg_perf = float(filt_daily["performance"].mean()) if len(filt_daily) else 0.0
avg_qual = float(filt_daily["quality"].mean()) if len(filt_daily) else 0.0
good_units = int(filt_daily["good_units"].sum())
ovr_spend = float(filt_daily["total_overhead_inr"].sum())
ovr_per_unit = ovr_spend / max(1, good_units)

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Plant OEE", f"{avg_oee * 100:.1f}%", delta=f"{(avg_oee - 0.85) * 100:+.1f} pp vs 85% target")
c2.metric("Availability", f"{avg_avail * 100:.1f}%")
c3.metric("Performance", f"{avg_perf * 100:.1f}%")
c4.metric("Quality Yield", f"{avg_qual * 100:.1f}%")
c5.metric("Overhead / Good Unit", f"INR {ovr_per_unit:.2f}")

tab1, tab2, tab3, tab4 = st.tabs(
    ["OEE Trend & Leaderboard", "Downtime Pareto & Shifts", "Overhead Economics", "Anomaly Monitor"]
)

with tab1:
    col1, col2 = st.columns([1.4, 1])
    fig_trend = px.line(
        filt_daily,
        x="shift_date",
        y=filt_daily["rolling_7d_oee"] * 100,
        color="machine_id",
        labels={"shift_date": "Date", "y": "7-Day Rolling OEE (%)"},
        title="7-Day Rolling OEE Trend by Machine",
        height=430,
    )
    fig_trend.add_hline(y=85, line_dash="dash", line_color="#1E8449", annotation_text="World-Class 85%")
    col1.plotly_chart(fig_trend, use_container_width=True)

    lb_filt = leaderboard[leaderboard["machine_id"].isin(selected_machines)].sort_values("oee")
    fig_lb = px.bar(
        lb_filt,
        x=lb_filt["oee"] * 100,
        y="machine_id",
        orientation="h",
        color="line_type",
        text=lb_filt["oee"].map(lambda v: f"{v * 100:.1f}%"),
        labels={"x": "180-Day OEE (%)", "machine_id": "Machine"},
        title="Machine OEE Leaderboard",
        height=430,
    )
    fig_lb.add_vline(x=85, line_dash="dash", line_color="#1E8449")
    col2.plotly_chart(fig_lb, use_container_width=True)

    st.dataframe(leaderboard[leaderboard["machine_id"].isin(selected_machines)], use_container_width=True, hide_index=True)

with tab2:
    col_a, col_b = st.columns([1.3, 1])
    fig_p = go.Figure()
    fig_p.add_bar(
        x=pareto["reason_code"],
        y=pareto["total_downtime_hrs"],
        name="Downtime Hours",
        marker_color="#2B5B84",
    )
    fig_p.add_scatter(
        x=pareto["reason_code"],
        y=pareto["cumulative_share"] * 100,
        name="Cumulative %",
        yaxis="y2",
        mode="lines+markers",
        line=dict(color="#C0392B", width=2.2),
    )
    fig_p.update_layout(
        title="Downtime Reason Pareto (180-Day Plant Total)",
        yaxis=dict(title="Downtime Hours"),
        yaxis2=dict(title="Cumulative %", overlaying="y", side="right", range=[0, 108]),
        legend=dict(orientation="h", y=-0.25),
        height=430,
    )
    col_a.plotly_chart(fig_p, use_container_width=True)

    fig_sh = px.bar(
        shifts,
        x="shift_id",
        y=["availability", "performance", "quality", "oee"],
        barmode="group",
        title="Shift-Wise OEE Decomposition (Day vs. Evening vs. Night)",
        height=430,
    )
    col_b.plotly_chart(fig_sh, use_container_width=True)

with tab3:
    fig_ovr = go.Figure()
    for col_name, label, color in [
        ("power_cost_inr", "Power Utility", "#1B365D"),
        ("labor_cost_inr", "Direct Labor", "#2B5B84"),
        ("fixed_overhead_inr", "Machine Fixed Depr.", "#64748B"),
        ("consumable_cost_inr", "Consumables", "#94A3B8"),
    ]:
        fig_ovr.add_bar(
            x=monthly_ovr["year_month"],
            y=monthly_ovr[col_name] / 1e5,
            name=label,
            marker_color=color,
        )
    fig_ovr.add_scatter(
        x=monthly_ovr["year_month"],
        y=monthly_ovr["overhead_per_good_unit_inr"],
        name="Overhead / Good Unit (INR)",
        yaxis="y2",
        mode="lines+markers",
        line=dict(color="#C0392B", width=2.5),
    )
    fig_ovr.update_layout(
        barmode="stack",
        title="Monthly Overhead Cost Stack (INR Lakhs) & Cost per Good Unit",
        yaxis=dict(title="Monthly Overhead (INR Lakhs)"),
        yaxis2=dict(title="INR / Good Unit", overlaying="y", side="right"),
        height=440,
    )
    st.plotly_chart(fig_ovr, use_container_width=True)
    st.dataframe(monthly_ovr, use_container_width=True, hide_index=True)

with tab4:
    anom_filt = anomalies[
        anomalies["machine_id"].isin(selected_machines)
        & (anomalies["shift_date"] >= date_range[0])
        & (anomalies["shift_date"] <= date_range[1])
    ]
    st.subheader(f"Flagged Operational Anomalies ({len(anom_filt)} Machine-Days)")
    st.dataframe(anom_filt, use_container_width=True, hide_index=True)
