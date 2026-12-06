"""Registro idempotente de las tablas Parquet del DW en Hive Metastore."""
from __future__ import annotations

import os
from pathlib import Path

from common import get_logger
from transform_spark import create_spark_session

logger = get_logger("hive_catalog")
DIMENSIONS = ("dim_fecha", "dim_clinica", "dim_profesional", "dim_servicio")
FACT_TABLE = "fact_citas"
DATABASE = "default"


def _has_parquet(path: Path) -> bool:
    return path.is_dir() and next(path.rglob("*.parquet"), None) is not None


def _sql_literal(value: str) -> str:
    return value.replace("'", "''")


def _register_table(spark, table_name: str, path: Path, partition_column: str | None = None) -> None:
    qualified = f"`{DATABASE}`.`{table_name}`"
    if not _has_parquet(path):
        logger.warning("Se omite %s: no hay archivos Parquet en %s", table_name, path)
        return

    frame = spark.read.option("basePath", str(path)).parquet(str(path))
    fields = [field for field in frame.schema.fields if field.name != partition_column]
    columns_ddl = ", ".join(f"`{field.name}` {field.dataType.simpleString()}" for field in fields)
    partition_ddl = f"PARTITIONED BY (`{partition_column}` STRING) " if partition_column else ""
    location = _sql_literal(path.resolve().as_posix())

    # DROP TABLE elimina únicamente el metadato porque la tabla se crea EXTERNAL;
    # los archivos Parquet del warehouse nunca se borran con esta operación.
    spark.sql(f"DROP TABLE IF EXISTS {qualified}")
    spark.sql(
        f"CREATE EXTERNAL TABLE {qualified} ({columns_ddl}) "
        f"{partition_ddl}STORED AS PARQUET LOCATION '{location}'"
    )
    if partition_column:
        spark.sql(f"REPAIR TABLE {qualified} SYNC PARTITIONS")
    spark.catalog.refreshTable(qualified)
    logger.info("Hive: registrada %s en %s", qualified, location)


def sync_warehouse_catalog(warehouse_dir: Path) -> None:
    """Sincroniza las cuatro dimensiones y fact_citas tras una publicación."""
    uri = os.getenv("HIVE_METASTORE_URI")
    if not uri:
        logger.info("HIVE_METASTORE_URI no definido; se omite registro de catálogo (modo pruebas).")
        return

    spark = create_spark_session("MediCitas_HiveCatalogSync")
    try:
        spark.sql(f"CREATE DATABASE IF NOT EXISTS `{DATABASE}`")
        for name in DIMENSIONS:
            _register_table(spark, name, Path(warehouse_dir) / name)
        _register_table(
            spark,
            FACT_TABLE,
            Path(warehouse_dir) / FACT_TABLE,
            partition_column="anio_mes",
        )
        logger.info("Catálogo Hive sincronizado correctamente.")
    finally:
        spark.stop()
