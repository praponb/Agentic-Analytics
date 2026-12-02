-- Order generator shared by the initial load (03_data.sql) and the hourly demo feeder
-- (service `demo-feeder`, which calls sales.add_demo_orders() at :55 every hour).
-- CREATE OR REPLACE, so it can also be re-applied to an existing database:
--   docker compose exec -T demo-postgres psql -U postgres -d sales_demo < demo-postgres/02_functions.sql

-- Adds one random order at p_at with up to p_max_lines lines; returns the number of lines added.
CREATE OR REPLACE FUNCTION sales.add_random_order(p_at timestamptz, p_max_lines int, p_status text)
RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    d       date := (p_at AT TIME ZONE 'Asia/Bangkok')::date;
    n       int;
    cust_id int;
    cust    record;
    rep     text;
    chan    text;
    n_lines int;
    course  record;
    seats   int;
    price   numeric;
    disc    numeric;
    used    text[] := '{}';
BEGIN
    SELECT coalesce(max(order_id), 0) + 1 INTO n FROM sales.orders;
    cust_id := 1 + floor(random() * (SELECT count(*) FROM sales.customers))::int;  -- drawn once
    SELECT * INTO STRICT cust FROM sales.customers WHERE customer_id = cust_id;
    -- 70% of deals go to the rep based in the customer's region (if there is one).
    SELECT rep_code INTO rep FROM sales.sales_reps WHERE home_region_id = cust.region_id AND is_active;
    IF rep IS NULL OR random() < 0.3 THEN
        rep := (ARRAY['REP01', 'REP01', 'REP02', 'REP02', 'REP03', 'REP04'])[1 + floor(random() * 6)::int];
    END IF;
    chan := (ARRAY['PUBLIC', 'PUBLIC', 'HYBRID', 'INHOUSE'])[1 + floor(random() * 4)::int];

    INSERT INTO sales.orders VALUES (
        n, 'SO-' || to_char(d, 'YYMM') || '-' || lpad(n::text, greatest(5, length(n::text)), '0'),
        cust.customer_id, rep, chan, p_status, p_at
    );

    n_lines := least(p_max_lines, CASE WHEN chan = 'INHOUSE' THEN 1 + floor(random() * 2)::int ELSE 1 + floor(random() * 3)::int END);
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
    RETURN n_lines;
END $$;

-- Demo feeder: 2-5 new orders (3% cancelled) timed within the last 50 minutes. Returns a log line.
CREATE OR REPLACE FUNCTION sales.add_demo_orders(p_orders int DEFAULT NULL)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    k     int := coalesce(p_orders, 2 + floor(random() * 4)::int);
    added int := 0;
BEGIN
    FOR j IN 1..k LOOP
        added := added + sales.add_random_order(now() - random() * interval '50 minutes', 3,
                                                CASE WHEN random() < 0.03 THEN 'cancelled' ELSE 'confirmed' END);
    END LOOP;
    RETURN format('added %s orders (%s lines); total %s lines', k, added, (SELECT count(*) FROM sales.order_lines));
END $$;
