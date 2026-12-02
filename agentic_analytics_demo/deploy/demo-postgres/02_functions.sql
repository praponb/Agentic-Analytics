-- Order generator shared by the initial load (03_data.sql) and the demo feeder
-- (service `demo-feeder`, which calls sales.add_demo_orders() 5 minutes before each refresh).
-- CREATE OR REPLACE, so it can also be re-applied to an existing database:
--   docker compose exec -T demo-postgres psql -U postgres -d sales_demo < demo-postgres/02_functions.sql

-- Price list by year (2024 = 1.00).
CREATE OR REPLACE FUNCTION sales.price_factor(d date) RETURNS numeric LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN d < date '2023-01-01' THEN 0.90
                WHEN d < date '2024-01-01' THEN 0.95
                WHEN d < date '2026-01-01' THEN 1.00
                ELSE 1.05 END
$$;

-- Adds one random order at p_at with up to p_max_lines lines; returns the number of lines added.
-- Uses only customers that existed, reps employed and courses on sale at that date.
CREATE OR REPLACE FUNCTION sales.add_random_order(p_at timestamptz, p_max_lines int, p_status text)
RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    d       date := (p_at AT TIME ZONE 'Asia/Bangkok')::date;
    n       int;
    cust    record;
    rep     text;
    chan    text;
    n_lines int;
    added   int := 0;
    course  record;
    seats   int;
    price   numeric;
    disc    numeric;
    used    text[] := '{}';
BEGIN
    SELECT * INTO cust FROM sales.customers WHERE created_at <= p_at ORDER BY random() LIMIT 1;
    IF NOT FOUND THEN
        SELECT * INTO STRICT cust FROM sales.customers ORDER BY created_at LIMIT 1;
    END IF;
    -- 70% of deals go to a rep based in the customer's region; otherwise any rep (Boonsom, the senior
    -- rep, twice as likely). Only reps employed on that day.
    IF random() < 0.7 THEN
        SELECT rep_code INTO rep FROM sales.sales_reps
        WHERE home_region_id = cust.region_id AND hired_on <= d AND (left_on IS NULL OR left_on > d)
        ORDER BY random() LIMIT 1;
    END IF;
    IF rep IS NULL THEN
        SELECT rep_code INTO rep FROM sales.sales_reps
        WHERE hired_on <= d AND (left_on IS NULL OR left_on > d)
        ORDER BY random() * CASE WHEN rep_code = 'REP01' THEN 0.5 ELSE 1 END LIMIT 1;
    END IF;
    IF rep IS NULL THEN
        RETURN 0;  -- nobody employed that day
    END IF;
    chan := (ARRAY['PUBLIC', 'PUBLIC', 'HYBRID', 'INHOUSE'])[1 + floor(random() * 4)::int];

    SELECT coalesce(max(order_id), 0) + 1 INTO n FROM sales.orders;
    INSERT INTO sales.orders VALUES (
        n, 'SO-' || to_char(d, 'YYMM') || '-' || lpad(n::text, greatest(5, length(n::text)), '0'),
        cust.customer_id, rep, chan, p_status, p_at
    );

    n_lines := least(p_max_lines, CASE WHEN chan = 'INHOUSE' THEN 1 + floor(random() * 2)::int ELSE 1 + floor(random() * 3)::int END);
    FOR i IN 1..n_lines LOOP
        SELECT * INTO course FROM sales.courses
        WHERE launched_on <= d AND (retired_on IS NULL OR retired_on > d) AND NOT (course_code = ANY (used))
        ORDER BY random() LIMIT 1;
        EXIT WHEN NOT FOUND;
        used := used || course.course_code;
        IF chan = 'INHOUSE' THEN
            seats := 1;  -- one private session for a group
            price := round(course.inhouse_price * (0.85 + random() * 0.3)::numeric, -3);
        ELSE
            seats := CASE WHEN chan = 'HYBRID' THEN 2 + floor(random() * 9)::int ELSE 1 + floor(power(random(), 1.6) * 12)::int END;
            price := course.list_price_per_seat;
        END IF;
        price := round(price * sales.price_factor(d), -1);
        disc := (ARRAY[0, 0, 0, 0, 0, 0, 0, 5, 5, 10])[1 + floor(random() * 10)::int];
        INSERT INTO sales.order_lines VALUES (n, i, course.course_code, seats, price, disc);
        added := added + 1;
    END LOOP;
    IF added = 0 THEN  -- no course on sale that day
        DELETE FROM sales.orders WHERE order_id = n;
    END IF;
    RETURN added;
END $$;

-- Initial load: exactly p_lines order lines between p_first and p_last (Bangkok business hours).
-- Business grows over time (p_growth < 1 favours later days); Songkran week and New Year are quiet;
-- no weekends. Orders older than 30 days are invoiced; 3% are cancelled.
CREATE OR REPLACE FUNCTION sales.generate_orders(p_first date, p_last date, p_lines int, p_growth float8 DEFAULT 0.7)
RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    span  int := p_last - p_first;
    lines int := 0;
    d     date;
BEGIN
    WHILE lines < p_lines LOOP
        d := p_first + floor(span * power(random(), p_growth))::int;
        CONTINUE WHEN extract(isodow FROM d) >= 6;
        CONTINUE WHEN (to_char(d, 'MM-DD') BETWEEN '04-10' AND '04-17' OR to_char(d, 'MM-DD') >= '12-24') AND random() < 0.7;
        lines := lines + sales.add_random_order(
            (d + time '09:00' + random() * interval '8 hours') AT TIME ZONE 'Asia/Bangkok',
            p_lines - lines,
            CASE WHEN random() < 0.03 THEN 'cancelled' WHEN d < p_last - 30 THEN 'invoiced' ELSE 'confirmed' END
        );
    END LOOP;
    RETURN lines;
END $$;

-- Renumbers all orders in date order (order_id 1 = oldest) and rebuilds the order numbers.
-- order_lines follows through ON UPDATE CASCADE. Used once after the initial load.
CREATE OR REPLACE FUNCTION sales.renumber_orders() RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    UPDATE sales.orders SET order_id = -order_id, order_number = 'tmp-' || order_id;
    WITH m AS (SELECT order_id, row_number() OVER (ORDER BY ordered_at, order_id DESC)::int AS n FROM sales.orders)
    UPDATE sales.orders o
    SET order_id = m.n,
        order_number = 'SO-' || to_char(o.ordered_at AT TIME ZONE 'Asia/Bangkok', 'YYMM') || '-'
                       || lpad(m.n::text, greatest(5, length(m.n::text)), '0')
    FROM m WHERE o.order_id = m.order_id;
END $$;

-- Targets per rep and fiscal year (October-September, named by its end year).
-- Past years: 90-115% of what the rep actually sold, so % of target varies.
-- Current year (in progress): last year's actual + 10%, for reps still employed.
CREATE OR REPLACE FUNCTION sales.recompute_targets(p_today date) RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    cur_fy int := extract(year FROM p_today)::int + CASE WHEN extract(month FROM p_today) >= 10 THEN 1 ELSE 0 END;
BEGIN
    DELETE FROM sales.rep_targets;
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
    SELECT rep_code, fiscal_year, round(net * (0.9 + random() * 0.25)::numeric, -4)
    FROM actual WHERE fiscal_year < cur_fy
    UNION ALL
    SELECT r.rep_code, cur_fy, round(coalesce(a.net * 1.1, 3000000), -4)
    FROM sales.sales_reps r
    LEFT JOIN actual a ON a.rep_code = r.rep_code AND a.fiscal_year = cur_fy - 1
    WHERE r.left_on IS NULL OR r.left_on > p_today;
    RETURN (SELECT count(*) FROM sales.rep_targets);
END $$;

-- Demo feeder: p_orders new orders (default 2-5; 3% cancelled) timed within the last p_window.
-- Returns a log line.
DROP FUNCTION IF EXISTS sales.add_demo_orders(int);  -- older one-argument version
CREATE OR REPLACE FUNCTION sales.add_demo_orders(p_orders int DEFAULT NULL, p_window interval DEFAULT interval '50 minutes')
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    k     int := coalesce(p_orders, 2 + floor(random() * 4)::int);
    added int := 0;
BEGIN
    FOR j IN 1..k LOOP
        added := added + sales.add_random_order(now() - random() * p_window, 3,
                                                CASE WHEN random() < 0.03 THEN 'cancelled' ELSE 'confirmed' END);
    END LOOP;
    RETURN format('added %s orders (%s lines); total %s lines', k, added, (SELECT count(*) FROM sales.order_lines));
END $$;

-- Only the superuser (the feeder) may run these; new functions are executable by PUBLIC by default.
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA sales FROM PUBLIC;
