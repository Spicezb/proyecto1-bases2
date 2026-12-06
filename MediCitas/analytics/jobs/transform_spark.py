"""Módulo 2: Transformaciones PySpark, calidad, cuarentena, deduplicación y SCD Tipo 2.

Requisitos cubiertos:
  - E2-5: Esquema explícito, normalización de fechas/zonas horarias, cuarentena con motivo,
          deduplicación entre ejecuciones y control de versiones (sin pandas ni bucles Python).
  - E2-7: Modelo estrella (fact_citas, dim_fecha, dim_clinica, dim_profesional, dim_servicio)
          con claves sustitutas determinísticas y partición mensual anio_mes.
  - E2-8: Reconstrucción únicamente de las particiones afectadas hacia staging/.
  - Módulo Grupo de 3: SCD Tipo 2 en dim_profesional con vigencias sin solapes y
          asociación histórica al instante de negocio created_at de la cita.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from common import (
    atomic_write_json,
    get_logger,
    get_zone_path,
    load_etl_config,
)
from schemas import (
    RAW_APPOINTMENTS_SCHEMA,
    RAW_CLINICS_SCHEMA,
    RAW_PROFESSIONALS_SCHEMA,
    RAW_SERVICES_SCHEMA,
    VALID_STATUSES,
)

logger = get_logger("transform_spark")


def create_spark_session(app_name: str) -> SparkSession:
    spark = (
        SparkSession.builder.appName(app_name)
        .master("local[*]")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.sources.partitionOverwriteMode", "dynamic")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.ui.enabled", "false")
        .config(
            "spark.hadoop.hive.metastore.uris",
            os.getenv("HIVE_METASTORE_URI", "thrift://hive-metastore:9083"),
        )
        .config("spark.sql.catalogImplementation", "hive")
        .config("spark.sql.warehouse.dir", "file:/tmp/spark-warehouse")
        .enableHiveSupport()
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    return spark


def normalize_timezone_col(col_expr):
    """Normaliza zonas horarias a formato IANA válido para Java ZoneId."""
    lowered = F.lower(F.trim(F.coalesce(col_expr, F.lit("UTC"))))
    return (
        F.when(lowered == "america/costa_rica", F.lit("America/Costa_Rica"))
        .when(lowered == "utc", F.lit("UTC"))
        .when(lowered == "", F.lit("UTC"))
        .otherwise(F.trim(col_expr))
    )


def build_dim_clinica(raw_clinics: DataFrame) -> DataFrame:
    return (
        raw_clinics.filter(F.col("clinic_id").isNotNull())
        .dropDuplicates(["clinic_id"])
        .select(
            F.abs(F.xxhash64(F.lit("clinica"), F.col("clinic_id"))).alias("clinica_sk"),
            F.col("clinic_id"),
            F.trim(F.col("clinic_name")).alias("clinic_name"),
            normalize_timezone_col(F.col("clinic_timezone")).alias("clinic_timezone"),
            F.coalesce(F.col("is_active"), F.lit(True)).alias("is_active"),
            F.to_timestamp(F.col("created_at")).alias("created_at"),
            F.to_timestamp(F.col("updated_at")).alias("updated_at"),
        )
    )


def build_dim_servicio(raw_services: DataFrame) -> DataFrame:
    return (
        raw_services.filter(
            F.col("clinic_id").isNotNull() & F.col("clinic_service_id").isNotNull()
        )
        .dropDuplicates(["clinic_id", "clinic_service_id"])
        .select(
            F.abs(
                F.xxhash64(F.lit("servicio"), F.col("clinic_id"), F.col("clinic_service_id"))
            ).alias("servicio_sk"),
            F.col("clinic_id"),
            F.col("clinic_service_id"),
            F.col("service_id"),
            F.trim(F.col("service_name")).alias("service_name"),
            F.col("specialty_id"),
            F.trim(F.col("specialty_name")).alias("specialty_name"),
            F.col("duration_minutes"),
            F.coalesce(F.col("is_active"), F.lit(True)).alias("is_active"),
            F.to_timestamp(F.col("created_at")).alias("created_at"),
            F.to_timestamp(F.col("updated_at")).alias("updated_at"),
        )
    )


def build_dim_profesional_scd2(
    spark: SparkSession,
    raw_professionals: DataFrame,
    warehouse_dim_prof_dir: Path,
) -> tuple[DataFrame, int]:
    """Construye dim_profesional con SCD Tipo 2 sobre especialidad principal y estado.

    Garantías:
      - Claves sustitutas estables por (clinic_id, clinic_professional_id, version_num).
      - Repetir el mismo snapshot NO crea nuevas versiones (comparación por attr_hash).
      - Intervalos [valid_from, valid_to) sin solapes.
    """
    incoming = (
        raw_professionals.filter(
            F.col("clinic_id").isNotNull() & F.col("clinic_professional_id").isNotNull()
        )
        .dropDuplicates(["clinic_id", "clinic_professional_id"])
        .select(
            F.col("clinic_id"),
            F.col("clinic_professional_id"),
            F.col("professional_id"),
            F.trim(F.col("license_id")).alias("license_id"),
            F.trim(F.col("professional_name")).alias("professional_name"),
            F.col("primary_specialty_id"),
            F.trim(F.col("primary_specialty_name")).alias("primary_specialty_name"),
            F.coalesce(F.col("is_active"), F.lit(True)).alias("is_active"),
            F.to_timestamp(F.col("created_at")).alias("created_at"),
            F.to_timestamp(F.col("updated_at")).alias("updated_at"),
        )
        .withColumn(
            "attr_hash",
            F.sha2(
                F.concat_ws(
                    "|",
                    F.coalesce(F.col("primary_specialty_id").cast("string"), F.lit("-1")),
                    F.lower(F.coalesce(F.col("primary_specialty_name"), F.lit(""))),
                    F.col("is_active").cast("string"),
                ),
                256,
            ),
        )
    )

    cols_order = [
        "profesional_sk",
        "clinic_id",
        "clinic_professional_id",
        "professional_id",
        "license_id",
        "professional_name",
        "primary_specialty_id",
        "primary_specialty_name",
        "is_active",
        "version_num",
        "valid_from",
        "valid_to",
        "is_current",
        "attr_hash",
    ]

    if not warehouse_dim_prof_dir.exists() or not any(warehouse_dim_prof_dir.glob("*.parquet")):
        initial_dim = (
            incoming.withColumn("version_num", F.lit(1))
            .withColumn(
                "profesional_sk",
                F.abs(
                    F.xxhash64(
                        F.lit("profesional"),
                        F.col("clinic_id"),
                        F.col("clinic_professional_id"),
                        F.col("version_num"),
                    )
                ),
            )
            .withColumn(
                "valid_from",
                F.coalesce(F.col("created_at"), F.col("updated_at"), F.current_timestamp()),
            )
            .withColumn("valid_to", F.lit(None).cast("timestamp"))
            .withColumn("is_current", F.lit(True))
            .select(*cols_order)
        )
        return initial_dim, initial_dim.count()

    existing = spark.read.parquet(str(warehouse_dim_prof_dir)).select(*cols_order)
    hist_closed = existing.filter(~F.col("is_current"))
    hist_current = existing.filter(F.col("is_current")).alias("curr")
    inc = incoming.alias("inc")

    joined = hist_current.join(
        inc,
        (F.col("curr.clinic_id") == F.col("inc.clinic_id"))
        & (F.col("curr.clinic_professional_id") == F.col("inc.clinic_professional_id")),
        how="full_outer",
    )

    # 1. Sin cambios o no presentes en el snapshot entrante: se conservan tal cual
    unchanged = joined.filter(
        F.col("curr.profesional_sk").isNotNull()
        & (
            F.col("inc.clinic_professional_id").isNull()
            | (F.col("curr.attr_hash") == F.col("inc.attr_hash"))
        )
    ).select([F.col(f"curr.{c}").alias(c) for c in cols_order])

    # 2. Profesionales cuyo atributo descriptivo cambió (cierre de versión vieja + apertura de nueva)
    changed_base = joined.filter(
        F.col("curr.profesional_sk").isNotNull()
        & F.col("inc.clinic_professional_id").isNotNull()
        & (F.col("curr.attr_hash") != F.col("inc.attr_hash"))
    ).withColumn(
        "change_ts",
        F.greatest(
            F.coalesce(F.col("inc.updated_at"), F.current_timestamp()),
            F.col("curr.valid_from") + F.expr("INTERVAL 1 SECOND"),
        ),
    )

    closed_old = changed_base.select(
        F.col("curr.profesional_sk").alias("profesional_sk"),
        F.col("curr.clinic_id").alias("clinic_id"),
        F.col("curr.clinic_professional_id").alias("clinic_professional_id"),
        F.col("curr.professional_id").alias("professional_id"),
        F.col("curr.license_id").alias("license_id"),
        F.col("curr.professional_name").alias("professional_name"),
        F.col("curr.primary_specialty_id").alias("primary_specialty_id"),
        F.col("curr.primary_specialty_name").alias("primary_specialty_name"),
        F.col("curr.is_active").alias("is_active"),
        F.col("curr.version_num").alias("version_num"),
        F.col("curr.valid_from").alias("valid_from"),
        F.col("change_ts").alias("valid_to"),
        F.lit(False).alias("is_current"),
        F.col("curr.attr_hash").alias("attr_hash"),
    )

    opened_new = (
        changed_base.withColumn("new_version_num", F.col("curr.version_num") + F.lit(1))
        .select(
            F.abs(
                F.xxhash64(
                    F.lit("profesional"),
                    F.col("inc.clinic_id"),
                    F.col("inc.clinic_professional_id"),
                    F.col("new_version_num"),
                )
            ).alias("profesional_sk"),
            F.col("inc.clinic_id").alias("clinic_id"),
            F.col("inc.clinic_professional_id").alias("clinic_professional_id"),
            F.col("inc.professional_id").alias("professional_id"),
            F.col("inc.license_id").alias("license_id"),
            F.col("inc.professional_name").alias("professional_name"),
            F.col("inc.primary_specialty_id").alias("primary_specialty_id"),
            F.col("inc.primary_specialty_name").alias("primary_specialty_name"),
            F.col("inc.is_active").alias("is_active"),
            F.col("new_version_num").alias("version_num"),
            F.col("change_ts").alias("valid_from"),
            F.lit(None).cast("timestamp").alias("valid_to"),
            F.lit(True).alias("is_current"),
            F.col("inc.attr_hash").alias("attr_hash"),
        )
    )

    # 3. Profesionales completamente nuevos
    brand_new = (
        joined.filter(F.col("curr.profesional_sk").isNull())
        .withColumn("new_version_num", F.lit(1))
        .select(
            F.abs(
                F.xxhash64(
                    F.lit("profesional"),
                    F.col("inc.clinic_id"),
                    F.col("inc.clinic_professional_id"),
                    F.col("new_version_num"),
                )
            ).alias("profesional_sk"),
            F.col("inc.clinic_id").alias("clinic_id"),
            F.col("inc.clinic_professional_id").alias("clinic_professional_id"),
            F.col("inc.professional_id").alias("professional_id"),
            F.col("inc.license_id").alias("license_id"),
            F.col("inc.professional_name").alias("professional_name"),
            F.col("inc.primary_specialty_id").alias("primary_specialty_id"),
            F.col("inc.primary_specialty_name").alias("primary_specialty_name"),
            F.col("inc.is_active").alias("is_active"),
            F.col("new_version_num").alias("version_num"),
            F.coalesce(F.col("inc.created_at"), F.col("inc.updated_at"), F.current_timestamp()).alias(
                "valid_from"
            ),
            F.lit(None).cast("timestamp").alias("valid_to"),
            F.lit(True).alias("is_current"),
            F.col("inc.attr_hash").alias("attr_hash"),
        )
    )

    new_versions_count = opened_new.count() + brand_new.count()
    full_dim = (
        hist_closed.unionByName(unchanged)
        .unionByName(closed_old)
        .unionByName(opened_new)
        .unionByName(brand_new)
    )
    return full_dim, new_versions_count


def build_dim_fecha(spark: SparkSession, start_date: str = "2024-01-01", end_date: str = "2028-12-31") -> DataFrame:
    """Genera dimensión fecha calendario completa en PySpark sin bucles Python."""
    return (
        spark.sql(
            f"SELECT explode(sequence(to_date('{start_date}'), to_date('{end_date}'), interval 1 day)) AS fecha"
        )
        .select(
            F.date_format(F.col("fecha"), "yyyyMMdd").cast("int").alias("fecha_sk"),
            F.col("fecha"),
            F.year(F.col("fecha")).alias("anio"),
            F.month(F.col("fecha")).alias("mes"),
            F.dayofmonth(F.col("fecha")).alias("dia"),
            F.date_format(F.col("fecha"), "yyyy-MM").alias("anio_mes"),
            F.quarter(F.col("fecha")).alias("trimestre"),
            F.dayofweek(F.col("fecha")).alias("dia_semana"),
            F.dayofweek(F.col("fecha")).isin(1, 7).alias("es_fin_de_semana"),
        )
    )


def split_valid_and_quarantine(
    raw_appointments: DataFrame,
    dim_clinica: DataFrame,
    dim_profesional: DataFrame,
    dim_servicio: DataFrame,
    batch_id: str,
) -> tuple[DataFrame, DataFrame]:
    """Valida campos obligatorios, coherencia temporal e integridad referencial en PySpark."""
    parsed = (
        raw_appointments.withColumn("ts_start", F.to_timestamp(F.col("scheduled_start_at")))
        .withColumn("ts_end", F.to_timestamp(F.col("scheduled_end_at")))
        .withColumn("ts_created", F.to_timestamp(F.col("created_at")))
        .withColumn("ts_updated", F.to_timestamp(F.col("updated_at")))
        .withColumn("norm_status", F.lower(F.trim(F.col("status_name"))))
        .withColumn("norm_tz", normalize_timezone_col(F.col("clinic_timezone")))
    )

    clinics_keys = dim_clinica.select(
        F.col("clinic_id").alias("_ref_clinic_id"),
        F.col("clinica_sk").alias("_ref_clinica_sk"),
    )
    profs_keys = (
        dim_profesional.select(
            F.col("clinic_id").alias("_ref_p_clinic_id"),
            F.col("clinic_professional_id").alias("_ref_prof_id"),
        )
        .dropDuplicates()
    )
    servs_keys = dim_servicio.select(
        F.col("clinic_id").alias("_ref_s_clinic_id"),
        F.col("clinic_service_id").alias("_ref_serv_id"),
        F.col("servicio_sk").alias("_ref_servicio_sk"),
    )

    checked = (
        parsed.join(clinics_keys, parsed["clinic_id"] == clinics_keys["_ref_clinic_id"], "left")
        .join(
            profs_keys,
            (parsed["clinic_id"] == profs_keys["_ref_p_clinic_id"])
            & (parsed["clinic_professional_id"] == profs_keys["_ref_prof_id"]),
            "left",
        )
        .join(
            servs_keys,
            (parsed["clinic_id"] == servs_keys["_ref_s_clinic_id"])
            & (parsed["clinic_service_id"] == servs_keys["_ref_serv_id"]),
            "left",
        )
    )

    reasons = F.array_compact(
        F.array(
            F.when(F.col("clinic_id").isNull(), F.lit("clinic_id_nulo")),
            F.when(F.col("appointment_id").isNull(), F.lit("appointment_id_nulo")),
            F.when(F.col("clinic_professional_id").isNull(), F.lit("clinic_professional_id_nulo")),
            F.when(F.col("clinic_service_id").isNull(), F.lit("clinic_service_id_nulo")),
            F.when(F.col("appointment_status_id").isNull(), F.lit("appointment_status_id_nulo")),
            F.when(
                F.col("norm_status").isNull() | ~F.col("norm_status").isin(VALID_STATUSES),
                F.lit("estado_invalido"),
            ),
            F.when(F.col("version").isNull() | (F.col("version") < 1), F.lit("version_invalida")),
            F.when(F.col("ts_start").isNull(), F.lit("scheduled_start_at_invalido")),
            F.when(F.col("ts_end").isNull(), F.lit("scheduled_end_at_invalido")),
            F.when(F.col("ts_created").isNull(), F.lit("created_at_invalido")),
            F.when(F.col("ts_updated").isNull(), F.lit("updated_at_invalido")),
            F.when(
                F.col("ts_start").isNotNull()
                & F.col("ts_end").isNotNull()
                & (F.col("ts_end") <= F.col("ts_start")),
                F.lit("rango_temporal_invalido"),
            ),
            F.when(
                F.col("clinic_id").isNotNull() & F.col("_ref_clinic_id").isNull(),
                F.lit("referencia_clinica_inexistente"),
            ),
            F.when(
                F.col("clinic_professional_id").isNotNull() & F.col("_ref_prof_id").isNull(),
                F.lit("referencia_profesional_inexistente"),
            ),
            F.when(
                F.col("clinic_service_id").isNotNull() & F.col("_ref_serv_id").isNull(),
                F.lit("referencia_servicio_inexistente"),
            ),
        )
    )

    evaluated = checked.withColumn("rejection_reason", F.concat_ws("; ", reasons))

    rejected = (
        evaluated.filter(F.col("rejection_reason") != "")
        .select(
            "clinic_id",
            "appointment_id",
            "previous_appointment_id",
            "clinic_professional_id",
            "clinic_service_id",
            "appointment_status_id",
            "status_name",
            "scheduled_start_at",
            "scheduled_end_at",
            "created_at",
            "updated_at",
            "version",
            "is_blocked",
            "clinic_timezone",
            "rejection_reason",
            F.lit(batch_id).alias("batch_id"),
            F.current_timestamp().alias("rejected_at"),
        )
    )

    valid = evaluated.filter(F.col("rejection_reason") == "").select(
        F.col("clinic_id"),
        F.col("appointment_id"),
        F.col("previous_appointment_id"),
        F.col("_ref_clinica_sk").alias("clinica_sk"),
        F.col("_ref_servicio_sk").alias("servicio_sk"),
        F.col("clinic_professional_id"),
        F.col("clinic_service_id"),
        F.col("appointment_status_id"),
        F.col("norm_status").alias("status_name"),
        F.col("ts_start").alias("scheduled_start_at"),
        F.col("ts_end").alias("scheduled_end_at"),
        F.col("ts_created").alias("created_at"),
        F.col("ts_updated").alias("updated_at"),
        F.col("version"),
        F.col("norm_tz").alias("clinic_timezone"),
    )

    return valid, rejected


def associate_scd2_professional(valid_facts: DataFrame, dim_profesional: DataFrame) -> DataFrame:
    """Asocia cada cita con la versión de dim_profesional vigente en su instante created_at."""
    f = valid_facts.alias("f")
    dp = dim_profesional.select(
        F.col("clinic_id").alias("dp_clinic_id"),
        F.col("clinic_professional_id").alias("dp_prof_id"),
        F.col("profesional_sk"),
        F.col("version_num"),
        F.col("valid_from"),
        F.col("valid_to"),
    ).alias("dp")

    joined = f.join(
        dp,
        (F.col("f.clinic_id") == F.col("dp.dp_clinic_id"))
        & (F.col("f.clinic_professional_id") == F.col("dp.dp_prof_id")),
        how="inner",
    ).withColumn(
        "in_vigencia",
        F.when(
            (F.col("f.created_at") >= F.col("dp.valid_from"))
            & (F.col("dp.valid_to").isNull() | (F.col("f.created_at") < F.col("dp.valid_to"))),
            F.lit(1),
        ).otherwise(F.lit(0)),
    )

    w = Window.partitionBy("f.clinic_id", "f.appointment_id").orderBy(
        F.desc("in_vigencia"), F.asc("dp.version_num")
    )

    return (
        joined.withColumn("_scd_rn", F.row_number().over(w))
        .filter(F.col("_scd_rn") == 1)
        .select(
            F.col("f.*"),
            F.col("dp.profesional_sk").alias("profesional_sk"),
        )
    )


def transform_batch(batch_id: str) -> dict[str, Any]:
    cfg = load_etl_config()
    raw_batch_dir = get_zone_path(cfg, "raw") / batch_id
    quarantine_batch_dir = get_zone_path(cfg, "quarantine") / batch_id
    staging_batch_dir = get_zone_path(cfg, "staging") / batch_id
    warehouse_dir = get_zone_path(cfg, "warehouse")

    if not raw_batch_dir.is_dir() or not (raw_batch_dir / "manifest.json").is_file():
        raise FileNotFoundError(f"Lote crudo inválido o sin manifest.json: {raw_batch_dir}")

    spark = create_spark_session(f"MediCitas_ETL_Transform_{batch_id}")
    try:
        files_cfg = cfg["extraction"]["entities"]

        raw_appointments = spark.read.schema(RAW_APPOINTMENTS_SCHEMA).json(
            str(raw_batch_dir / files_cfg["appointments"]["file"])
        )
        raw_clinics = spark.read.schema(RAW_CLINICS_SCHEMA).json(
            str(raw_batch_dir / files_cfg["clinics"]["file"])
        )
        raw_professionals = spark.read.schema(RAW_PROFESSIONALS_SCHEMA).json(
            str(raw_batch_dir / files_cfg["professionals"]["file"])
        )
        raw_services = spark.read.schema(RAW_SERVICES_SCHEMA).json(
            str(raw_batch_dir / files_cfg["services"]["file"])
        )

        read_count = raw_appointments.count()

        # 1. Dimensiones
        dim_clinica = build_dim_clinica(raw_clinics).cache()
        dim_servicio = build_dim_servicio(raw_services).cache()
        dim_profesional, scd2_new_versions = build_dim_profesional_scd2(
            spark, raw_professionals, warehouse_dir / "dim_profesional"
        )
        dim_profesional = dim_profesional.cache()
        dim_fecha = build_dim_fecha(spark)

        # 2. Validación de calidad y cuarentena
        valid_raw, rejected = split_valid_and_quarantine(
            raw_appointments, dim_clinica, dim_profesional, dim_servicio, batch_id
        )
        rejected = rejected.cache()
        rejected_count = rejected.count()

        if quarantine_batch_dir.exists():
            shutil.rmtree(quarantine_batch_dir)
        if rejected_count > 0:
            rejected.coalesce(1).write.mode("overwrite").parquet(
                str(quarantine_batch_dir / "rejected_appointments")
            )

        # 3. Deduplicación intra-lote por (clinic_id, appointment_id) conservando mayor versión
        w_intra = Window.partitionBy("clinic_id", "appointment_id").orderBy(
            F.desc("version"), F.desc("updated_at")
        )
        valid_dedup = (
            valid_raw.withColumn("_rn", F.row_number().over(w_intra))
            .filter(F.col("_rn") == 1)
            .drop("_rn")
        )
        valid_count = valid_dedup.count()

        # 4. Asociación histórica SCD2 por created_at + medidas y claves de fecha en hora local de clínica
        enriched = associate_scd2_professional(valid_dedup, dim_profesional)

        local_start = F.from_utc_timestamp(F.col("scheduled_start_at"), F.col("clinic_timezone"))
        local_created = F.from_utc_timestamp(F.col("created_at"), F.col("clinic_timezone"))

        fact_cols = [
            "clinic_id",
            "appointment_id",
            "previous_appointment_id",
            "clinica_sk",
            "profesional_sk",
            "servicio_sk",
            "fecha_creacion_sk",
            "fecha_atencion_sk",
            "clinic_professional_id",
            "clinic_service_id",
            "appointment_status_id",
            "status_name",
            "scheduled_start_at",
            "scheduled_end_at",
            "created_at",
            "updated_at",
            "duracion_minutos",
            "anticipacion_horas",
            "es_reprogramada",
            "version",
            "last_batch_id",
            "anio_mes",
        ]

        incoming_facts = enriched.select(
            F.col("clinic_id"),
            F.col("appointment_id"),
            F.col("previous_appointment_id"),
            F.col("clinica_sk"),
            F.col("profesional_sk"),
            F.col("servicio_sk"),
            F.date_format(local_created, "yyyyMMdd").cast("int").alias("fecha_creacion_sk"),
            F.date_format(local_start, "yyyyMMdd").cast("int").alias("fecha_atencion_sk"),
            F.col("clinic_professional_id"),
            F.col("clinic_service_id"),
            F.col("appointment_status_id"),
            F.col("status_name"),
            F.col("scheduled_start_at"),
            F.col("scheduled_end_at"),
            F.col("created_at"),
            F.col("updated_at"),
            (
                (F.unix_timestamp(F.col("scheduled_end_at")) - F.unix_timestamp(F.col("scheduled_start_at")))
                / F.lit(60.0)
            ).alias("duracion_minutos"),
            (
                (F.unix_timestamp(F.col("scheduled_start_at")) - F.unix_timestamp(F.col("created_at")))
                / F.lit(3600.0)
            ).alias("anticipacion_horas"),
            (F.col("status_name") == F.lit("reprogramada")).alias("es_reprogramada"),
            F.col("version"),
            F.lit(batch_id).alias("last_batch_id"),
            F.date_format(local_start, "yyyy-MM").alias("anio_mes"),
        ).cache()

        # 5. Reconstrucción incremental SOLO de particiones afectadas (combinando warehouse previo + lote)
        warehouse_facts_dir = warehouse_dir / "fact_citas"
        affected_partitions: list[str] = [
            r["anio_mes"]
            for r in incoming_facts.select("anio_mes").distinct().collect()
            if r["anio_mes"] is not None
        ]

        has_existing_facts = warehouse_facts_dir.exists() and any(
            warehouse_facts_dir.rglob("*.parquet")
        )

        if valid_count > 0 and has_existing_facts:
            existing_all = spark.read.parquet(str(warehouse_facts_dir)).select(*fact_cols)

            # Detectar también particiones previas si alguna cita cambió de mes
            incoming_keys = incoming_facts.select("clinic_id", "appointment_id").distinct()
            prev_parts_for_keys = [
                r["anio_mes"]
                for r in existing_all.join(incoming_keys, ["clinic_id", "appointment_id"], "inner")
                .select("anio_mes")
                .distinct()
                .collect()
            ]
            affected_partitions = sorted(set(affected_partitions) | set(prev_parts_for_keys))

            existing_affected = existing_all.filter(
                F.col("anio_mes").isin(affected_partitions)
            ).cache()

            # Conservar profesional_sk histórico original para citas ya existentes (regla SCD2)
            prev_prof_sk = existing_affected.select(
                "clinic_id",
                "appointment_id",
                F.col("profesional_sk").alias("_prev_profesional_sk"),
            )
            incoming_preserving_scd = (
                incoming_facts.join(prev_prof_sk, ["clinic_id", "appointment_id"], "left")
                .withColumn(
                    "profesional_sk",
                    F.coalesce(F.col("_prev_profesional_sk"), F.col("profesional_sk")),
                )
                .drop("_prev_profesional_sk")
            )

            combined = existing_affected.withColumn("_src_prio", F.lit(0)).unionByName(
                incoming_preserving_scd.withColumn("_src_prio", F.lit(1))
            )

            # Gana siempre la versión más alta; ante empate, prevalece el registro ya publicado
            w_inter = Window.partitionBy("clinic_id", "appointment_id").orderBy(
                F.desc("version"), F.desc("updated_at"), F.asc("_src_prio")
            )
            staged_facts = (
                combined.withColumn("_rn", F.row_number().over(w_inter))
                .filter(F.col("_rn") == 1)
                .select(*fact_cols)
                .cache()
            )
        else:
            affected_partitions = sorted(set(affected_partitions))
            staged_facts = incoming_facts.select(*fact_cols).cache()

        staged_fact_rows = staged_facts.count()

        # 6. Escribir en zona de preparación staging/<batch_id>/
        if staging_batch_dir.exists():
            shutil.rmtree(staging_batch_dir)
        staging_batch_dir.mkdir(parents=True, exist_ok=True)

        dim_clinica.coalesce(1).write.mode("overwrite").parquet(str(staging_batch_dir / "dim_clinica"))
        dim_servicio.coalesce(1).write.mode("overwrite").parquet(str(staging_batch_dir / "dim_servicio"))
        dim_profesional.coalesce(1).write.mode("overwrite").parquet(
            str(staging_batch_dir / "dim_profesional")
        )
        dim_fecha.coalesce(1).write.mode("overwrite").parquet(str(staging_batch_dir / "dim_fecha"))

        if staged_fact_rows > 0:
            (
                staged_facts.repartition("anio_mes")
                .write.mode("overwrite")
                .partitionBy("anio_mes")
                .parquet(str(staging_batch_dir / "fact_citas"))
            )

        staging_manifest = {
            "batch_id": batch_id,
            "status": "STAGED",
            "transformed_at": datetime.now(timezone.utc).isoformat(),
            "metrics": {
                "read_count": read_count,
                "valid_count": valid_count,
                "rejected_count": rejected_count,
                "staged_fact_rows": staged_fact_rows,
                "scd2_total_versions": dim_profesional.count(),
                "scd2_new_versions": scd2_new_versions,
            },
            "affected_partitions": affected_partitions,
            "quarantine_path": str(quarantine_batch_dir / "rejected_appointments")
            if rejected_count > 0
            else None,
            "staging_path": str(staging_batch_dir),
        }

        atomic_write_json(staging_batch_dir / "staging_manifest.json", staging_manifest)
        logger.info(
            "Transformación Spark completada | batch=%s | leidas=%d | validas=%d | rechazadas=%d | particiones=%s",
            batch_id,
            read_count,
            valid_count,
            rejected_count,
            affected_partitions,
        )
        return staging_manifest
    finally:
        spark.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Job PySpark de transformación y staging")
    parser.add_argument("--batch-id", required=True, help="Identificador del lote crudo en raw/")
    args = parser.parse_args()
    try:
        res = transform_batch(args.batch_id)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    except Exception as exc:
        logger.error("Error en transformación Spark para lote %s: %s", args.batch_id, exc)
        sys.exit(1)
