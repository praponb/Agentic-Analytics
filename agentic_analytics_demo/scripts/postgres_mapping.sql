-- Maps the PostgreSQL source (attached read-only as `src`) onto the dashboard's two inputs.
-- Run in DuckDB by scripts/extract_postgres.py; it must create the views `sales` and `targets`.
-- Written for the demo ERP in deploy/demo-postgres/. Adjust this file for a different source.

-- One row per order line; cancelled orders are left out.
-- Discounts are folded into unit_price, because the marts model amount = quantity x unit_price.
CREATE VIEW sales AS
SELECT
    o.order_number || '-' || l.line_no                                        AS "Order ID",
    CAST(timezone('Asia/Bangkok', o.ordered_at) AS DATE)                       AS sale_date,
    r.rep_code                                                                 AS rep_id,
    r.first_name                                                               AS rep_name,
    g.region_name                                                              AS region,      -- the customer's region
    c.title                                                                    AS course_name,
    CASE o.channel WHEN 'PUBLIC' THEN 'Public' WHEN 'INHOUSE' THEN 'In-house' WHEN 'HYBRID' THEN 'Hybrid' END
                                                                               AS channel_type,
    l.seats                                                                    AS quantity,
    CAST(round(l.unit_price * (1 - l.discount_pct / 100), 2) AS DECIMAL(12, 2)) AS unit_price,
    CAST(l.seats * round(l.unit_price * (1 - l.discount_pct / 100), 2) AS DECIMAL(14, 2)) AS amount,
    o.order_number                                                             AS order_number
FROM src.sales.order_lines l
JOIN src.sales.orders      o USING (order_id)
JOIN src.sales.sales_reps  r ON r.rep_code = o.rep_code
JOIN src.sales.customers   k ON k.customer_id = o.customer_id
JOIN src.sales.regions     g ON g.region_id = k.region_id
JOIN src.sales.courses     c ON c.course_code = l.course_code
WHERE o.status <> 'cancelled';

CREATE VIEW targets AS
SELECT t.rep_code AS rep_id, r.first_name AS rep_name, CAST(t.fiscal_year AS INTEGER) AS fiscal_year,
       CAST(t.target_thb AS DOUBLE) AS annual_target
FROM src.sales.rep_targets t
JOIN src.sales.sales_reps r USING (rep_code);
