-- Demo source database for the hosted dashboard: a small training-company ERP.
-- Runs once, when the demo-postgres volume is first created (docker-entrypoint-initdb.d).
-- Shaped differently from the dashboard's input on purpose; scripts/postgres_mapping.sql maps it.

CREATE SCHEMA sales;

CREATE TABLE sales.regions (
    region_id   smallint PRIMARY KEY,
    region_name text NOT NULL UNIQUE
);

CREATE TABLE sales.sales_reps (
    rep_code       text PRIMARY KEY,
    first_name     text NOT NULL,
    last_name      text NOT NULL,
    email          text NOT NULL UNIQUE,
    home_region_id smallint NOT NULL REFERENCES sales.regions,
    hired_on       date NOT NULL,
    left_on        date,                          -- NULL while still employed
    is_active      boolean GENERATED ALWAYS AS (left_on IS NULL) STORED
);

CREATE TABLE sales.courses (
    course_code         text PRIMARY KEY,
    title               text NOT NULL UNIQUE,
    category            text NOT NULL,
    list_price_per_seat numeric(10,2) NOT NULL,  -- public / hybrid classes, per seat
    inhouse_price       numeric(10,2) NOT NULL,  -- private class at the customer, per session
    launched_on         date NOT NULL,
    retired_on          date                     -- NULL while still on sale
);

CREATE TABLE sales.customers (
    customer_id  integer PRIMARY KEY,
    company_name text NOT NULL UNIQUE,
    segment      text NOT NULL CHECK (segment IN ('Enterprise', 'SME', 'Government', 'Education')),
    region_id    smallint NOT NULL REFERENCES sales.regions,
    created_at   timestamptz NOT NULL
);

CREATE TABLE sales.orders (
    order_id     integer PRIMARY KEY,
    order_number text NOT NULL UNIQUE,
    customer_id  integer NOT NULL REFERENCES sales.customers,
    rep_code     text NOT NULL REFERENCES sales.sales_reps,
    channel      text NOT NULL CHECK (channel IN ('PUBLIC', 'INHOUSE', 'HYBRID')),
    status       text NOT NULL CHECK (status IN ('confirmed', 'invoiced', 'cancelled')),
    ordered_at   timestamptz NOT NULL
);

CREATE TABLE sales.order_lines (
    order_id     integer NOT NULL REFERENCES sales.orders ON UPDATE CASCADE,
    line_no      smallint NOT NULL,
    course_code  text NOT NULL REFERENCES sales.courses,
    seats        integer NOT NULL CHECK (seats > 0),
    unit_price   numeric(10,2) NOT NULL,          -- before discount
    discount_pct numeric(4,1) NOT NULL DEFAULT 0,
    PRIMARY KEY (order_id, line_no)
);

-- Fiscal year runs October-September and is named by its END year (FY2026 = Oct 2025 - Sep 2026).
CREATE TABLE sales.rep_targets (
    rep_code    text NOT NULL REFERENCES sales.sales_reps,
    fiscal_year smallint NOT NULL,
    target_thb  numeric(14,2) NOT NULL,
    PRIMARY KEY (rep_code, fiscal_year)
);

CREATE INDEX ON sales.orders (ordered_at);
CREATE INDEX ON sales.orders (rep_code);
