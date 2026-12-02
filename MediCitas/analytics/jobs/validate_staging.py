"""Módulo 3: Validación integral de staging/ antes de publicar al warehouse.

Requisitos cubiertos:
  - E2-7: Valida en el ETL unicidad, campos obligatorios y referencias entre hechos y dimensiones.
  - E2-8: Validación previa a sustituir los datos visibles en warehouse/.
  - Módulo Grupo de 3: Verifica invariantes SCD Tipo 2 en dim_profesional (una sola versión
    vigente por clave de negocio, profesional_sk único y cero solapes de vigencia).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pyspark.sql import SparkSession, Window
from pyspark.sql import functions as F

from common import (
    atomic_write_json,
    get_logger,
    get_zone_path,
    load_etl_config,
    read_json,
)

logger = get_logger("validate_staging")


def create_spark_session(app_name: str) -> SparkSession:
    spark = (
        SparkSession.builder.appName(app_name)
        .master("local[*]")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    return spark


def validate_staging_batch(batch_id: str) -> dict[str, Any]:
    cfg = load_etl_config()
    staging_batch_dir = get_zone_path(cfg, "staging") / batch_id
    manifest_path = staging_batch_dir / "staging_manifest.json"

    manifest = read_json(manifest_path, default=None)
    if not manifest:
        raise FileNotFoundError(f"No existe staging_manifest.json en {staging_batch_dir}")

    if manifest.get("status") not in {"STAGED", "VALIDATED"}:
        raise ValueError(
            f"Estado inválido en staging_manifest.json para {batch_id}: {manifest.get('status')}"
        )

    errors: list[str] = []
    spark = create_spark_session(f"MediCitas_ETL_ValidateStaging_{batch_id}")
    try:
        # 1. Verificar existencia de las 4 dimensiones
        dim_names = ["dim_clinica", "dim_servicio", "dim_profesional", "dim_fecha"]
        dims = {}
        for d in dim_names:
            d_path = staging_batch_dir / d
            if not d_path.is_dir() or not any(d_path.glob("*.parquet")):
                errors.append(f"Dimensión faltante o vacía en staging: {d}")
            else:
                dims[d] = spark.read.parquet(str(d_path)).cache()

        if errors:
            raise ValueError("; ".join(errors))

        # 2. Validar invariantes SCD Tipo 2 en dim_profesional
        dp = dims["dim_profesional"]
        total_prof_rows = dp.count()
        distinct_sk = dp.select("profesional_sk").distinct().count()
        if total_prof_rows != distinct_sk:
            errors.append(
                f"Claves sustitutas profesional_sk duplicadas en dim_profesional ({total_prof_rows} vs {distinct_sk})."
            )

        bad_current = (
            dp.groupBy("clinic_id", "clinic_professional_id")
            .agg(F.sum(F.when(F.col("is_current"), 1).otherwise(0)).alias("curr_cnt"))
            .filter(F.col("curr_cnt") != 1)
            .count()
        )
        if bad_current > 0:
            errors.append(
                f"SCD2 inválido: {bad_current} profesional(es) no tienen exactamente una versión is_current=true."
            )

        w_scd = Window.partitionBy("clinic_id", "clinic_professional_id").orderBy(
            F.asc("valid_from"), F.asc("version_num")
        )
        overlaps = (
            dp.withColumn("next_valid_from", F.lead("valid_from").over(w_scd))
            .filter(
                F.col("next_valid_from").isNotNull()
                & (F.col("valid_to").isNull() | (F.col("valid_to") > F.col("next_valid_from")))
            )
            .count()
        )
        if overlaps > 0:
            errors.append(f"SCD2 inválido: se detectaron {overlaps} solape(s) de vigencia en dim_profesional.")

        # 3. Validar fact_citas (si el lote tiene hechos en staging)
        staged_fact_rows = int(manifest.get("metrics", {}).get("staged_fact_rows", 0))
        facts_dir = staging_batch_dir / "fact_citas"
        actual_fact_rows = 0

        if staged_fact_rows > 0:
            if not facts_dir.is_dir() or not any(facts_dir.rglob("*.parquet")):
                errors.append("fact_citas esperado en staging pero no se encontraron archivos Parquet.")
            else:
                facts = spark.read.parquet(str(facts_dir)).cache()
                actual_fact_rows = facts.count()

                if actual_fact_rows != staged_fact_rows:
                    errors.append(
                        f"Conteo inconsistente en fact_citas: manifest={staged_fact_rows} vs real={actual_fact_rows}."
                    )

                # Unicidad por (clinic_id, appointment_id)
                dup_keys = (
                    facts.groupBy("clinic_id", "appointment_id")
                    .count()
                    .filter(F.col("count") > 1)
                    .count()
                )
                if dup_keys > 0:
                    errors.append(f"Se encontraron {dup_keys} clave(s) (clinic_id, appointment_id) duplicadas.")

                # Campos obligatorios no nulos
                mandatory_cols = [
                    "clinic_id",
                    "appointment_id",
                    "clinica_sk",
                    "profesional_sk",
                    "servicio_sk",
                    "fecha_creacion_sk",
                    "fecha_atencion_sk",
                    "status_name",
                    "version",
                    "anio_mes",
                ]
                for col_name in mandatory_cols:
                    null_cnt = facts.filter(F.col(col_name).isNull()).count()
                    if null_cnt > 0:
                        errors.append(f"Columna obligatoria '{col_name}' tiene {null_cnt} valor(es) nulo(s).")

                # Integridad referencial contra las 4 dimensiones
                orphan_clinica = facts.join(
                    dims["dim_clinica"].select("clinica_sk"), "clinica_sk", "left_anti"
                ).count()
                if orphan_clinica > 0:
                    errors.append(f"Integridad referencial rota: {orphan_clinica} hecho(s) sin dim_clinica.")

                orphan_prof = facts.join(
                    dp.select("profesional_sk"), "profesional_sk", "left_anti"
                ).count()
                if orphan_prof > 0:
                    errors.append(f"Integridad referencial rota: {orphan_prof} hecho(s) sin dim_profesional.")

                orphan_serv = facts.join(
                    dims["dim_servicio"].select("servicio_sk"), "servicio_sk", "left_anti"
                ).count()
                if orphan_serv > 0:
                    errors.append(f"Integridad referencial rota: {orphan_serv} hecho(s) sin dim_servicio.")

                dim_fecha_sk = dims["dim_fecha"].select("fecha_sk")
                orphan_f_atencion = facts.join(
                    dim_fecha_sk, facts["fecha_atencion_sk"] == dim_fecha_sk["fecha_sk"], "left_anti"
                ).count()
                if orphan_f_atencion > 0:
                    errors.append(
                        f"Integridad referencial rota: {orphan_f_atencion} hecho(s) sin dim_fecha (atención)."
                    )

                orphan_f_creacion = facts.join(
                    dim_fecha_sk, facts["fecha_creacion_sk"] == dim_fecha_sk["fecha_sk"], "left_anti"
                ).count()
                if orphan_f_creacion > 0:
                    errors.append(
                        f"Integridad referencial rota: {orphan_f_creacion} hecho(s) sin dim_fecha (creación)."
                    )

        if errors:
            manifest["validation_status"] = "FAILED"
            manifest["validation_errors"] = errors
            manifest["validated_at"] = datetime.now(timezone.utc).isoformat()
            atomic_write_json(manifest_path, manifest)
            raise ValueError(" | ".join(errors))

        manifest["status"] = "VALIDATED"
        manifest["validation_status"] = "PASSED"
        manifest["validation_errors"] = []
        manifest["validated_at"] = datetime.now(timezone.utc).isoformat()
        atomic_write_json(manifest_path, manifest)

        summary = {
            "batch_id": batch_id,
            "validation_status": "PASSED",
            "validated_fact_rows": actual_fact_rows,
            "scd2_versions_verified": total_prof_rows,
            "affected_partitions": manifest.get("affected_partitions", []),
        }
        logger.info("Validación de staging PASSED para lote %s: %s", batch_id, summary)
        return summary
    finally:
        spark.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Valida staging/<batch_id>/ antes de publicar")
    parser.add_argument("--batch-id", required=True, help="Identificador del lote en staging/")
    args = parser.parse_args()
    try:
        res = validate_staging_batch(args.batch_id)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    except Exception as exc:
        logger.error("Validación de staging fallida para %s: %s", args.batch_id, exc)
        sys.exit(1)
