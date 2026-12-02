#!/bin/sh
# analytics-postgres: holds the published marts (database `warehouse`, read by Cube) and Metabase's
# own settings (database `metabase_app`). Runs once, when the volume is created.
#   marts_writer  owns `warehouse`; the refresher publishes the marts with it after each refresh
#   cube_reader   read-only on the marts (grants are renewed by every publish)
#   metabase      owns `metabase_app` only
# Passwords come from deploy/analytics.env through docker-compose.yml and are never printed.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v marts_pw="$MARTS_WRITER_PASSWORD" -v cube_pw="$CUBE_READER_PASSWORD" -v mb_pw="$METABASE_DB_PASSWORD" <<'SQL'
CREATE ROLE marts_writer LOGIN PASSWORD :'marts_pw';
CREATE ROLE cube_reader LOGIN PASSWORD :'cube_pw';
CREATE ROLE metabase LOGIN PASSWORD :'mb_pw';

CREATE DATABASE warehouse OWNER marts_writer;
REVOKE ALL ON DATABASE warehouse FROM PUBLIC;
GRANT CONNECT ON DATABASE warehouse TO cube_reader;

-- Created last: the healthcheck waits for it, so a half-finished init never reports healthy.
CREATE DATABASE metabase_app OWNER metabase;
REVOKE ALL ON DATABASE metabase_app FROM PUBLIC;
SQL

echo "analytics-postgres: roles and databases created"
