#!/usr/bin/env bash
set -euo pipefail

# Validar variables de entorno del usuario de extracción OLAP
: "${POSTGRES_USER:?Variable POSTGRES_USER no definida}"
: "${POSTGRES_DB:?Variable POSTGRES_DB no definida}"

ETL_READER_USER="${ETL_READER_USER:-medicitas_etl_reader}"
ETL_READER_PASSWORD="${ETL_READER_PASSWORD:-etl_reader123}"

psql \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  --set=ON_ERROR_STOP=1 \
  --set="ETL_READER_USER=$ETL_READER_USER" \
  --set="ETL_READER_PASSWORD=$ETL_READER_PASSWORD" <<'SQL'

SELECT format(
    'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE',
    :'ETL_READER_USER',
    :'ETL_READER_PASSWORD'
)
WHERE NOT EXISTS (
    SELECT 1 FROM pg_roles
    WHERE rolname = :'ETL_READER_USER'
)
\gexec

-- Sincronizar la contraseña aunque el rol ya existiera en el volumen PostgreSQL.
SELECT format(
    'ALTER ROLE %I WITH LOGIN PASSWORD %L',
    :'ETL_READER_USER',
    :'ETL_READER_PASSWORD'
)
\gexec

GRANT rol_etl_lectura TO :"ETL_READER_USER";

SQL

echo "Usuario de extracción OLAP ($ETL_READER_USER) creado y configurado correctamente."
