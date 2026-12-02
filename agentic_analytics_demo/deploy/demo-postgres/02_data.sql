-- Mock data: exactly 10,000 order lines from 2025-01-01 to 2026-12-01 (Bangkok time).
-- Deterministic (setseed), so every fresh volume gets the same data.
-- Reps, regions, courses and channels match the dashboard's dbt accepted_values.

SELECT setseed(0.20261202);

INSERT INTO sales.regions VALUES
    (1, 'Bangkok'), (2, 'Central'), (3, 'East'), (4, 'North'), (5, 'Northeast'), (6, 'South');

INSERT INTO sales.sales_reps VALUES
    ('REP01', 'Boonsom', 'Rattanakul', 'boonsom@example.com', 1, '2021-03-01', true),
    ('REP02', 'Wipa',    'Srisuk',     'wipa@example.com',    2, '2022-06-15', true),
    ('REP03', 'Somchai', 'Jaidee',     'somchai@example.com', 4, '2023-01-09', true),
    ('REP04', 'Napa',    'Thongdee',   'napa@example.com',    6, '2024-08-01', true);

INSERT INTO sales.courses VALUES
    ('PBI-101', 'Power BI Essentials', 'Analytics',   6500, 55000),
    ('PY-201',  'Python for Data',     'Programming', 7500, 60000),
    ('FAB-301', 'Microsoft Fabric',    'Analytics',   9500, 72000),
    ('XLS-110', 'Excel Advanced',      'Office',      4500, 45000),
    ('AI-150',  'AI & Copilot',        'AI',          8900, 75000),
    ('DM-120',  'Digital Marketing',   'Marketing',   5900, 50000);

-- 300 customers: 10 prefixes x 10 industries x 3 legal forms; Bangkok-heavy, like the real market.
INSERT INTO sales.customers
SELECT row_number() OVER () AS customer_id,
       p || ' ' || i || ' ' || f AS company_name,
       (ARRAY['Enterprise', 'SME', 'SME', 'Government', 'Education'])[1 + floor(random() * 5)::int],
       (ARRAY[1, 1, 1, 1, 2, 2, 3, 4, 5, 6])[1 + floor(random() * 10)::int],
       timestamptz '2023-01-01 00:00+07' + random() * interval '700 days'
FROM unnest(ARRAY['Siam', 'Chao Phraya', 'Lanna', 'Isan', 'Andaman', 'Rattanakosin', 'Krungthep', 'Mekong', 'Ayutthaya', 'Sukhothai']) p,
     unnest(ARRAY['Logistics', 'Foods', 'Bank', 'Hospital', 'University', 'Retail', 'Energy', 'Telecom', 'Insurance', 'Motors']) i,
     unnest(ARRAY['Co., Ltd.', 'PCL', 'Group']) f;

DO $$
DECLARE
    target_lines constant int := 10000;
    first_day    constant date := date '2025-01-01';
    last_day     constant date := date '2026-12-01';
    span         int := last_day - first_day;
    lines        int := 0;
    n            int := 0;
    d            date;
    cust_id      int;
    cust         record;
    rep          text;
    chan         text;
    n_lines      int;
    course       record;
    seats        int;
    price        numeric;
    disc         numeric;
    used         text[];
BEGIN
    WHILE lines < target_lines LOOP
        -- Business grows over time (later days more likely); Songkran week and New Year are quiet; no weekends.
        d := first_day + floor(span * power(random(), 0.8))::int;
        CONTINUE WHEN extract(isodow FROM d) >= 6;
        CONTINUE WHEN (to_char(d, 'MM-DD') BETWEEN '04-10' AND '04-17' OR to_char(d, 'MM-DD') >= '12-24') AND random() < 0.7;

        n := n + 1;
        cust_id := 1 + floor(random() * 300)::int;  -- drawn once (random() in a WHERE runs per row)
        SELECT * INTO STRICT cust FROM sales.customers WHERE customer_id = cust_id;
        -- 70% of deals go to the rep based in the customer's region (if there is one).
        SELECT rep_code INTO rep FROM sales.sales_reps WHERE home_region_id = cust.region_id;
        IF rep IS NULL OR random() < 0.3 THEN
            rep := (ARRAY['REP01', 'REP01', 'REP02', 'REP02', 'REP03', 'REP04'])[1 + floor(random() * 6)::int];
        END IF;
        chan := (ARRAY['PUBLIC', 'PUBLIC', 'HYBRID', 'INHOUSE'])[1 + floor(random() * 4)::int];

        INSERT INTO sales.orders VALUES (
            n,
            'SO-' || to_char(d, 'YYMM') || '-' || lpad(n::text, 5, '0'),
            cust.customer_id, rep, chan,
            CASE WHEN random() < 0.03 THEN 'cancelled' WHEN d < last_day - 30 THEN 'invoiced' ELSE 'confirmed' END,
            (d + time '09:00' + random() * interval '8 hours') AT TIME ZONE 'Asia/Bangkok'
        );

        n_lines := least(target_lines - lines, CASE WHEN chan = 'INHOUSE' THEN 1 + floor(random() * 2)::int ELSE 1 + floor(random() * 3)::int END);
        used := '{}';
        FOR i IN 1..n_lines LOOP
            SELECT * INTO course FROM sales.courses WHERE NOT (course_code = ANY (used)) ORDER BY random() LIMIT 1;
            used := used || course.course_code;
            IF chan = 'INHOUSE' THEN
                seats := 1;  -- one private session for a group
                price := round(course.inhouse_price * (0.85 + random() * 0.3)::numeric, -3);
            ELSE
                seats := CASE WHEN chan = 'HYBRID' THEN 2 + floor(random() * 9)::int ELSE 1 + floor(power(random(), 1.6) * 12)::int END;
                price := course.list_price_per_seat;
            END IF;
            IF d >= date '2026-01-01' THEN price := round(price * 1.05, -1); END IF;  -- 2026 price list
            disc := (ARRAY[0, 0, 0, 0, 0, 0, 0, 5, 5, 10])[1 + floor(random() * 10)::int];
            INSERT INTO sales.order_lines VALUES (n, i, course.course_code, seats, price, disc);
        END LOOP;
        lines := lines + n_lines;
    END LOOP;
END $$;

-- Targets per rep and fiscal year, set near what each rep actually sold (90-115%) so % of target varies.
-- FY2025 (Oct 2024 - Sep 2025) has data from January only; FY2027 is in progress, so its target is
-- based on FY2026 plus 10% growth.
WITH actual AS (
    SELECT o.rep_code,
           extract(year FROM o.ordered_at AT TIME ZONE 'Asia/Bangkok')::int
             + CASE WHEN extract(month FROM o.ordered_at AT TIME ZONE 'Asia/Bangkok') >= 10 THEN 1 ELSE 0 END AS fiscal_year,
           sum(l.seats * l.unit_price * (1 - l.discount_pct / 100)) AS net
    FROM sales.orders o JOIN sales.order_lines l USING (order_id)
    WHERE o.status <> 'cancelled'
    GROUP BY 1, 2
)
INSERT INTO sales.rep_targets
SELECT rep_code, fiscal_year, round(net * (0.9 + random() * 0.25)::numeric, -4) FROM actual WHERE fiscal_year IN (2025, 2026)
UNION ALL
SELECT rep_code, 2027, round(net * 1.1, -4) FROM actual WHERE fiscal_year = 2026;

ANALYZE;
