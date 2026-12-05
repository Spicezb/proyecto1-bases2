"""Prueba de integración CA3: reprocesar un lote sin cambiar el warehouse.

Ejecutar dentro del contenedor airflow-scheduler, con acceso al volumen
/data/medicitas y a los jobs del ETL en /opt/airflow/jobs.

IMPORTANTE: esta prueba vuelve a publicar datos. Ejecutarla únicamente
sobre un entorno de pruebas y sin otras publicaciones concurrentes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

from pyspark.sql import SparkSession, functions as F

DATA_ROOT = Path("/data/medicitas")
JOBS_DIR = Path("/opt/airflow/jobs")
TABLES = ("fact_citas", "dim_clinica", "dim_servicio", "dim_profesional", "dim_fecha")


def warehouse_snapshot() -> dict[str, dict[str, object]]:
    spark = SparkSession.builder.master("local[*]").appName("CA3-idempotencia").getOrCreate()
    try:
        result: dict[str, dict[str, object]] = {}
        for table in TABLES:
            folder = DATA_ROOT / "warehouse" / table
            if not folder.is_dir():
                raise RuntimeError(f"No existe la tabla Parquet: {folder}")
            df = spark.read.parquet(str(folder))
            # Ordenar las filas y sus atributos para comparar contenido lógico,
            # sin depender del orden de lectura ni de los nombres de archivos.
            rows = sorted(
                json.dumps(json.loads(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                for value in df.toJSON().collect()
            )
            digest = hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()
            result[table] = {"rows": len(rows), "sha256": digest}
            if table == "fact_citas":
                duplicate_count = (
                    df.groupBy("clinic_id", "appointment_id")
                    .count()
                    .filter(F.col("count") > 1)
                    .count()
                )
                result[table]["duplicate_keys"] = duplicate_count
        return result
    finally:
        spark.stop()


def run_job(name: str, batch_id: str) -> None:
    command = [sys.executable, str(JOBS_DIR / name), "--batch-id", batch_id]
    print(f"\nEjecutando {name} para {batch_id}...", flush=True)
    subprocess.run(command, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="CA3: verificar idempotencia del ETL de MediCitas")
    parser.add_argument("--batch-id", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.batch_id):
        parser.error("El identificador de lote solo admite letras, números, '_' y '-'.")

    if (DATA_ROOT / "control" / "publishing.lock").exists():
        raise RuntimeError("Existe publishing.lock; resolver esa publicación antes de ejecutar CA3.")
    raw_manifest = DATA_ROOT / "raw" / args.batch_id / "manifest.json"
    if not raw_manifest.is_file():
        raise FileNotFoundError(f"No se encontró el manifiesto crudo del lote: {raw_manifest}")

    before = warehouse_snapshot()
    print("\nANTES:")
    print(json.dumps(before, indent=2, ensure_ascii=False))
    if before["fact_citas"]["duplicate_keys"] != 0:
        raise AssertionError("El warehouse ya contiene duplicados antes del reprocesamiento.")

    for job in ("transform_spark.py", "validate_staging.py", "publish_warehouse.py"):
        run_job(job, args.batch_id)

    after = warehouse_snapshot()
    print("\nDESPUÉS:")
    print(json.dumps(after, indent=2, ensure_ascii=False))

    if before != after:
        print("\nCA3 FALLÓ: cambió el contenido del warehouse tras repetir el lote.", file=sys.stderr)
        return 1

    print("\nCA3 PASSED: mismos hechos y dimensiones, mismas huellas, cero claves duplicadas.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"\nCA3 ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
