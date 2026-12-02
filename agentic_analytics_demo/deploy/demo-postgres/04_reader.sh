#!/bin/sh
# Read-only login for the dashboard's refresher. READER_PASSWORD comes from deploy/demo-postgres.env
# (server only, mode 600, created by deploy.sh); it is passed as a psql variable, never echoed.
set -eu
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v pw="$READER_PASSWORD" <<'SQL'
CREATE ROLE dashboard_reader LOGIN PASSWORD :'pw';
ALTER ROLE dashboard_reader SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE sales_demo TO dashboard_reader;
GRANT USAGE ON SCHEMA sales TO dashboard_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA sales TO dashboard_reader;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA sales FROM PUBLIC;  -- only the feeder (superuser) adds orders
SQL
