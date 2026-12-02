-- Shop-Floor MIS OEE & Production Overhead Analytical Queries (SQLite)
-- Standard TPM/Nakajima OEE = Availability * Performance * Quality

-- @name: daily_machine_oee
WITH dt_agg AS (
    SELECT
        shift_date,
        shift_id,
        machine_id,
        SUM(downtime_min) AS downtime_min
    FROM fact_downtime
    GROUP BY shift_date, shift_id, machine_id
),
scrap_agg AS (
    SELECT
        shift_date,
        shift_id,
        machine_id,
        SUM(scrap_units) AS scrap_units,
        SUM(rework_units) AS rework_units
    FROM fact_scrap
    GROUP BY shift_date, shift_id, machine_id
),
shift_joined AS (
    SELECT
        p.shift_date,
        p.shift_id,
        p.machine_id,
        m.machine_name,
        m.line_type,
        m.ideal_cycle_sec,
        p.planned_run_min,
        MIN(p.planned_run_min, COALESCE(d.downtime_min, 0.0)) AS downtime_min,
        MAX(0.0, p.planned_run_min - COALESCE(d.downtime_min, 0.0)) AS run_time_min,
        p.actual_units_produced,
        MIN(p.actual_units_produced, COALESCE(s.scrap_units, 0)) AS scrap_units,
        COALESCE(s.rework_units, 0) AS rework_units,
        MAX(0, p.actual_units_produced - MIN(p.actual_units_produced, COALESCE(s.scrap_units, 0))) AS good_units,
        o.kwh_consumed * o.tariff_inr_per_kwh AS power_cost_inr,
        o.labor_hours * o.labor_rate_inr AS labor_cost_inr,
        (p.planned_run_min / 60.0) * m.fixed_overhead_inr_hr AS fixed_overhead_inr,
        o.consumable_cost_inr
    FROM fact_shift_production p
    INNER JOIN dim_machine m ON m.machine_id = p.machine_id
    LEFT JOIN dt_agg d
        ON d.shift_date = p.shift_date
        AND d.shift_id = p.shift_id
        AND d.machine_id = p.machine_id
    LEFT JOIN scrap_agg s
        ON s.shift_date = p.shift_date
        AND s.shift_id = p.shift_id
        AND s.machine_id = p.machine_id
    LEFT JOIN fact_overhead o
        ON o.shift_date = p.shift_date
        AND o.shift_id = p.shift_id
        AND o.machine_id = p.machine_id
),
daily AS (
    SELECT
        shift_date,
        machine_id,
        machine_name,
        line_type,
        ideal_cycle_sec,
        SUM(planned_run_min) AS planned_min,
        SUM(downtime_min) AS downtime_min,
        SUM(run_time_min) AS run_min,
        SUM(actual_units_produced) AS total_units,
        SUM(good_units) AS good_units,
        SUM(scrap_units) AS scrap_units,
        ROUND(SUM(power_cost_inr + labor_cost_inr + fixed_overhead_inr + consumable_cost_inr), 2) AS total_overhead_inr
    FROM shift_joined
    GROUP BY shift_date, machine_id, machine_name, line_type, ideal_cycle_sec
),
oee_calc AS (
    SELECT
        *,
        ROUND(run_min / NULLIF(planned_min, 0), 4) AS availability,
        ROUND(
            CASE
                WHEN run_min > 0 THEN MIN(1.0, (ideal_cycle_sec * total_units / 60.0) / run_min)
                ELSE 0.0
            END,
            4
        ) AS performance,
        ROUND(
            CASE WHEN total_units > 0 THEN good_units * 1.0 / total_units ELSE 0.0 END,
            4
        ) AS quality
    FROM daily
),
oee_final AS (
    SELECT
        *,
        ROUND(availability * performance * quality, 4) AS oee,
        ROUND(total_overhead_inr / NULLIF(good_units, 0), 2) AS overhead_per_good_unit_inr
    FROM oee_calc
)
SELECT
    *,
    ROUND(
        AVG(oee) OVER (
            PARTITION BY machine_id
            ORDER BY shift_date
            ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
        ),
        4
    ) AS rolling_7d_oee
FROM oee_final
ORDER BY shift_date, machine_id;

-- @name: machine_leaderboard
WITH dt_agg AS (
    SELECT shift_date, shift_id, machine_id, SUM(downtime_min) AS downtime_min
    FROM fact_downtime
    GROUP BY shift_date, shift_id, machine_id
),
scrap_agg AS (
    SELECT shift_date, shift_id, machine_id, SUM(scrap_units) AS scrap_units
    FROM fact_scrap
    GROUP BY shift_date, shift_id, machine_id
),
shift_kpi AS (
    SELECT
        p.machine_id,
        m.machine_name,
        m.line_type,
        m.ideal_cycle_sec,
        p.planned_run_min,
        MIN(p.planned_run_min, COALESCE(d.downtime_min, 0.0)) AS downtime_min,
        MAX(0.0, p.planned_run_min - COALESCE(d.downtime_min, 0.0)) AS run_min,
        p.actual_units_produced,
        MIN(p.actual_units_produced, COALESCE(s.scrap_units, 0)) AS scrap_units,
        MAX(0, p.actual_units_produced - MIN(p.actual_units_produced, COALESCE(s.scrap_units, 0))) AS good_units,
        o.kwh_consumed * o.tariff_inr_per_kwh
            + o.labor_hours * o.labor_rate_inr
            + (p.planned_run_min / 60.0) * m.fixed_overhead_inr_hr
            + o.consumable_cost_inr AS total_overhead_inr
    FROM fact_shift_production p
    INNER JOIN dim_machine m ON m.machine_id = p.machine_id
    LEFT JOIN dt_agg d ON d.shift_date = p.shift_date AND d.shift_id = p.shift_id AND d.machine_id = p.machine_id
    LEFT JOIN scrap_agg s ON s.shift_date = p.shift_date AND s.shift_id = p.shift_id AND s.machine_id = p.machine_id
    LEFT JOIN fact_overhead o ON o.shift_date = p.shift_date AND o.shift_id = p.shift_id AND o.machine_id = p.machine_id
),
agg AS (
    SELECT
        machine_id,
        machine_name,
        line_type,
        COUNT(*) AS shifts_logged,
        ROUND(SUM(downtime_min) / 60.0, 1) AS total_downtime_hrs,
        SUM(good_units) AS total_good_units,
        SUM(scrap_units) AS total_scrap_units,
        ROUND(SUM(run_min) / NULLIF(SUM(planned_run_min), 0), 4) AS availability,
        ROUND(MIN(1.0, (AVG(ideal_cycle_sec) * SUM(actual_units_produced) / 60.0) / NULLIF(SUM(run_min), 0)), 4) AS performance,
        ROUND(SUM(good_units) * 1.0 / NULLIF(SUM(actual_units_produced), 0), 4) AS quality,
        ROUND(SUM(scrap_units) * 1.0 / NULLIF(SUM(actual_units_produced), 0), 4) AS scrap_rate,
        ROUND(SUM(total_overhead_inr), 2) AS total_overhead_inr,
        ROUND(SUM(total_overhead_inr) / NULLIF(SUM(good_units), 0), 2) AS overhead_per_good_unit_inr
    FROM shift_kpi
    GROUP BY machine_id, machine_name, line_type
)
SELECT
    *,
    ROUND(availability * performance * quality, 4) AS oee,
    RANK() OVER (ORDER BY (availability * performance * quality) DESC) AS oee_rank
FROM agg
ORDER BY oee DESC;

-- @name: shift_oee_summary
WITH dt_agg AS (
    SELECT shift_date, shift_id, machine_id, SUM(downtime_min) AS downtime_min
    FROM fact_downtime
    GROUP BY shift_date, shift_id, machine_id
),
scrap_agg AS (
    SELECT shift_date, shift_id, machine_id, SUM(scrap_units) AS scrap_units
    FROM fact_scrap
    GROUP BY shift_date, shift_id, machine_id
),
shift_rows AS (
    SELECT
        p.shift_id,
        p.planned_run_min,
        MAX(0.0, p.planned_run_min - COALESCE(d.downtime_min, 0.0)) AS run_min,
        MIN(p.planned_run_min, COALESCE(d.downtime_min, 0.0)) AS downtime_min,
        m.ideal_cycle_sec,
        p.actual_units_produced,
        MAX(0, p.actual_units_produced - MIN(p.actual_units_produced, COALESCE(s.scrap_units, 0))) AS good_units,
        MIN(p.actual_units_produced, COALESCE(s.scrap_units, 0)) AS scrap_units,
        o.kwh_consumed * o.tariff_inr_per_kwh
            + o.labor_hours * o.labor_rate_inr
            + (p.planned_run_min / 60.0) * m.fixed_overhead_inr_hr
            + o.consumable_cost_inr AS total_overhead_inr
    FROM fact_shift_production p
    INNER JOIN dim_machine m ON m.machine_id = p.machine_id
    LEFT JOIN dt_agg d ON d.shift_date = p.shift_date AND d.shift_id = p.shift_id AND d.machine_id = p.machine_id
    LEFT JOIN scrap_agg s ON s.shift_date = p.shift_date AND s.shift_id = p.shift_id AND s.machine_id = p.machine_id
    LEFT JOIN fact_overhead o ON o.shift_date = p.shift_date AND o.shift_id = p.shift_id AND o.machine_id = p.machine_id
),
per_shift_calc AS (
    SELECT
        shift_id,
        run_min / NULLIF(planned_run_min, 0) AS avail,
        CASE WHEN run_min > 0 THEN MIN(1.0, (ideal_cycle_sec * actual_units_produced / 60.0) / run_min) ELSE 0.0 END AS perf,
        CASE WHEN actual_units_produced > 0 THEN good_units * 1.0 / actual_units_produced ELSE 0.0 END AS qual,
        downtime_min,
        good_units,
        scrap_units,
        actual_units_produced,
        total_overhead_inr
    FROM shift_rows
)
SELECT
    shift_id,
    COUNT(*) AS machine_shifts,
    ROUND(AVG(avail), 4) AS availability,
    ROUND(AVG(perf), 4) AS performance,
    ROUND(AVG(qual), 4) AS quality,
    ROUND(AVG(avail * perf * qual), 4) AS oee,
    ROUND(SUM(downtime_min) / 60.0, 1) AS downtime_hrs,
    ROUND(SUM(scrap_units) * 1.0 / NULLIF(SUM(actual_units_produced), 0), 4) AS scrap_rate,
    ROUND(SUM(total_overhead_inr) / NULLIF(SUM(good_units), 0), 2) AS overhead_per_good_unit_inr
FROM per_shift_calc
GROUP BY shift_id
ORDER BY shift_id;

-- @name: downtime_pareto
WITH reason_agg AS (
    SELECT
        reason_code,
        COUNT(*) AS event_count,
        ROUND(SUM(downtime_min), 1) AS total_downtime_min,
        ROUND(SUM(downtime_min) / 60.0, 1) AS total_downtime_hrs,
        ROUND(AVG(downtime_min), 1) AS avg_event_min
    FROM fact_downtime
    GROUP BY reason_code
)
SELECT
    *,
    RANK() OVER (ORDER BY total_downtime_min DESC) AS pareto_rank,
    ROUND(total_downtime_min / NULLIF(SUM(total_downtime_min) OVER (), 0), 4) AS downtime_share,
    ROUND(
        SUM(total_downtime_min) OVER (
            ORDER BY total_downtime_min DESC, reason_code ASC
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) / NULLIF(SUM(total_downtime_min) OVER (), 0),
        4
    ) AS cumulative_share
FROM reason_agg
ORDER BY total_downtime_min DESC;

-- @name: monthly_overhead_trend
WITH scrap_agg AS (
    SELECT shift_date, shift_id, machine_id, SUM(scrap_units) AS scrap_units
    FROM fact_scrap
    GROUP BY shift_date, shift_id, machine_id
),
monthly AS (
    SELECT
        SUBSTR(p.shift_date, 1, 7) AS year_month,
        SUM(MAX(0, p.actual_units_produced - MIN(p.actual_units_produced, COALESCE(s.scrap_units, 0)))) AS good_units,
        ROUND(SUM(o.kwh_consumed * o.tariff_inr_per_kwh), 2) AS power_cost_inr,
        ROUND(SUM(o.labor_hours * o.labor_rate_inr), 2) AS labor_cost_inr,
        ROUND(SUM((p.planned_run_min / 60.0) * m.fixed_overhead_inr_hr), 2) AS fixed_overhead_inr,
        ROUND(SUM(o.consumable_cost_inr), 2) AS consumable_cost_inr
    FROM fact_shift_production p
    INNER JOIN dim_machine m ON m.machine_id = p.machine_id
    LEFT JOIN scrap_agg s ON s.shift_date = p.shift_date AND s.shift_id = p.shift_id AND s.machine_id = p.machine_id
    LEFT JOIN fact_overhead o ON o.shift_date = p.shift_date AND o.shift_id = p.shift_id AND o.machine_id = p.machine_id
    GROUP BY SUBSTR(p.shift_date, 1, 7)
),
totals AS (
    SELECT
        *,
        ROUND(power_cost_inr + labor_cost_inr + fixed_overhead_inr + consumable_cost_inr, 2) AS total_overhead_inr,
        ROUND(
            (power_cost_inr + labor_cost_inr + fixed_overhead_inr + consumable_cost_inr) / NULLIF(good_units, 0),
            2
        ) AS overhead_per_good_unit_inr
    FROM monthly
)
SELECT
    *,
    ROUND(
        overhead_per_good_unit_inr - LAG(overhead_per_good_unit_inr) OVER (ORDER BY year_month),
        2
    ) AS mom_unit_overhead_delta_inr
FROM totals
ORDER BY year_month;
