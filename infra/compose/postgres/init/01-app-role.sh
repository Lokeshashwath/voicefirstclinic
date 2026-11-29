#!/bin/sh
# Creates the non-owner application role. The app connects as this role so that
# PostgreSQL row-level security is enforced (owners/superusers bypass RLS).
# Table privileges are granted by the Alembic migrations.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  DO \$\$
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${POSTGRES_APP_USER}') THEN
      CREATE ROLE ${POSTGRES_APP_USER} LOGIN PASSWORD '${POSTGRES_APP_PASSWORD}'
        NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
  END
  \$\$;
  GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO ${POSTGRES_APP_USER};
EOSQL

# Test database for the backend test-suite (development only; production sets SKIP_TEST_DATABASE=1).
if [ "${SKIP_TEST_DATABASE:-0}" != "1" ]; then
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  CREATE DATABASE ${POSTGRES_DB}_test OWNER ${POSTGRES_USER};
  GRANT CONNECT ON DATABASE ${POSTGRES_DB}_test TO ${POSTGRES_APP_USER};
EOSQL
fi
