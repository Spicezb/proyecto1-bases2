-- Inicialización de bases de datos de metadatos analíticos (separadas del OLTP)
-- airflow_db se crea automáticamente vía POSTGRES_DB; aquí preparamos también
-- metastore_db (Hive Metastore) y superset_db (Apache Superset) para la fase DW.

SELECT 'CREATE DATABASE metastore_db'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'metastore_db')\gexec

SELECT 'CREATE DATABASE superset_db'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'superset_db')\gexec
