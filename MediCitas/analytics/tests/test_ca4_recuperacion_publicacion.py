"""CA4: publicación Parquet interrumpida y recuperación en una copia aislada.

Ejecutar DENTRO de airflow-scheduler:
    python /tmp/test_ca4_recuperacion_publicacion.py

Lee el warehouse existente, pero NO escribe en /data/medicitas.
Crea un warehouse temporal con dos particiones, simula una falla entre ambas y
verifica lock, registro, reanudación, integridad y control de carga.
No comprueba todavía que Superset/Spark Thrift respeten publishing.lock:
esa integración corresponde a la barrera de lectura de la plataforma analítica.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path


DIMENSIONS = ("dim_clinica", "dim_servicio", "dim_profesional", "dim_fecha")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def read_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)


def spark_fingerprint(spark, parquet_dir: Path) -> tuple[int, str]:
    # Evitar metadatos de archivos obsoletos tras los reemplazos de directorios.
    spark.catalog.refreshByPath(str(parquet_dir))
    df = spark.read.parquet(str(parquet_dir))
    rows = sorted(df.toJSON().collect())
    digest = hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()
    return len(rows), digest


def execute_publisher(jobs_dir: Path, batch_id: str, env: dict, *options: str) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-u", str(jobs_dir / "publish_warehouse.py"), "--batch-id", batch_id, *options]
    result = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    print("\n$ publish_warehouse.py --batch-id", batch_id, " ".join(options))
    print("exit_code:", result.returncode)
    if result.stdout.strip():
        print(result.stdout.strip())
    if result.stderr.strip():
        print(result.stderr.strip())
    return result


def test_ca4_publish(jobs_dir: Path, config_path: Path, production_root: Path) -> None:
    require((jobs_dir / "publish_warehouse.py").is_file(), "Falta publish_warehouse.py")
    require(config_path.is_file(), "Falta etl_config.json")
    require(not (production_root / "control" / "publishing.lock").exists(), "Hay publicación productiva en curso; no iniciar esta prueba")
    prod_wh = production_root / "warehouse"
    prod_facts = prod_wh / "fact_citas"
    parts = sorted(p.name.split("=", 1)[1] for p in prod_facts.iterdir() if p.is_dir() and p.name.startswith("anio_mes="))
    require(len(parts) >= 2, "Se requieren al menos dos particiones de fact_citas para simular una falla intermedia")
    parts = parts[:2]
    for dim in DIMENSIONS:
        require((prod_wh / dim).is_dir(), f"No existe dimensión de origen: {dim}")
    batch_id = "batch_ca4_publish_" + uuid.uuid4().hex[:12]
    print("CA4: publicación interrumpida y recuperación controlada")
    print("Lote de prueba:", batch_id)
    print("Particiones:", parts)
    print("Warehouse de producción (solo lectura):", prod_wh)

    from pyspark.sql import SparkSession
    from pyspark.sql import functions as F
    spark = (SparkSession.builder.master("local[*]").appName("MediCitas_CA4_Publicacion")
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.ui.enabled", "false").getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    try:
        real_before = {part: spark_fingerprint(spark, prod_facts / f"anio_mes={part}") for part in parts}
        with tempfile.TemporaryDirectory(prefix="medicitas_ca4_publish_") as temp_name:
            root = Path(temp_name).resolve()
            require(root != production_root.resolve(), "El directorio temporal coincide con el productivo")
            isolated_wh = root / "warehouse"
            stage = root / "staging" / batch_id
            control = root / "control"
            control.mkdir(parents=True)
            for dim in DIMENSIONS:
                shutil.copytree(prod_wh / dim, isolated_wh / dim)
                shutil.copytree(prod_wh / dim, stage / dim)
            for part in parts:
                shutil.copytree(prod_facts / f"anio_mes={part}", isolated_wh / "fact_citas" / f"anio_mes={part}")
                source = isolated_wh / "fact_citas" / f"anio_mes={part}"
                # Variación sintética para que el ensayo detecte publicaciones reales.
                # Los cambios NO afectan la base OLTP ni el warehouse productivo.
                df = spark.read.parquet(str(source))
                require("version" in df.columns, "Se esperaba columna version en fact_citas")
                require(df.limit(1).count() > 0, f"Partición vacía {part}")
                mutated = df.withColumn("version", F.col("version") + F.lit(1))
                out = stage / "fact_citas" / f"anio_mes={part}"
                out.parent.mkdir(parents=True, exist_ok=True)
                mutated.coalesce(1).write.mode("overwrite").parquet(str(out))

            write_json(stage / "staging_manifest.json", {
                "batch_id": batch_id,
                "status": "STAGED",
                "validation_status": "PASSED",  # datos sintéticos derivados de Parquet ya válido
                "affected_partitions": parts,
                "metrics": {"ca4_test_only": True},
            })
            load_state = control / "load_state.json"
            baseline = {"batches": {"baseline": {"status": "APPLIED"}}, "last_applied_batch_id": "baseline"}
            write_json(load_state, baseline)
            before = {part: spark_fingerprint(spark, isolated_wh / "fact_citas" / f"anio_mes={part}") for part in parts}
            expected = {part: spark_fingerprint(spark, stage / "fact_citas" / f"anio_mes={part}") for part in parts}
            for part in parts:
                require(before[part] != expected[part], f"La modificación sintética no cambió la partición {part}")
                require(before[part][0] == expected[part][0], "El staging cambió el total de hechos")

            env = os.environ.copy()
            env["ETL_CONFIG_PATH"] = str(config_path)
            env["DATALAKE_PATH"] = str(root)
            failed = execute_publisher(jobs_dir, batch_id, env, "--simulate-crash-mid-publish")
            require(failed.returncode != 0, "La simulación debía interrumpirse")
            require("Interrupción simulada" in (failed.stdout + failed.stderr), "No ocurrió la falla controlada esperada")
            lock = control / "publishing.lock"
            registry_path = control / "publish_registry.json"
            require(lock.exists(), "La falla dejó el warehouse sin publishing.lock")
            require(read_json(lock).get("batch_id") == batch_id, "publishing.lock apunta a otro lote")
            registry = read_json(registry_path)
            require(registry.get("status") == "FAILED_PARTIAL", "El registro no quedó como FAILED_PARTIAL")
            require(registry["partitions"][parts[0]] == "COMMITTED", "Primera partición no se marcó COMMITTED")
            require(registry["partitions"][parts[1]] == "PENDING", "La segunda partición debía seguir PENDING")
            require(read_json(load_state) == baseline, "load_state avanzó tras publicación incompleta")
            require(spark_fingerprint(spark, isolated_wh / "fact_citas" / f"anio_mes={parts[0]}") == expected[parts[0]], "Primera partición no quedó publicada")
            require(spark_fingerprint(spark, isolated_wh / "fact_citas" / f"anio_mes={parts[1]}") == before[parts[1]], "La partición pendiente cambió indebidamente")
            print("[OK] Publicación parcial detectada; lock activo y load_state sin avanzar.")

            blocked = execute_publisher(jobs_dir, batch_id, env)
            require(blocked.returncode != 0 and "publishing.lock" in (blocked.stdout + blocked.stderr), "Se permitió otra publicación mientras existía el lock")
            print("[OK] Nueva publicación normal rechazada mientras la recuperación está pendiente.")

            resumed = execute_publisher(jobs_dir, batch_id, env, "--recover", "--action", "resume")
            require(resumed.returncode == 0, "No se pudo reanudar la publicación")
            require(not lock.exists(), "El lock no fue liberado tras recuperarse")
            final_registry = read_json(registry_path)
            require(final_registry.get("status") == "COMPLETED", "La publicación no terminó como COMPLETED")
            require(all(s == "COMMITTED" for s in final_registry["partitions"].values()), "Hay particiones sin COMMITTED")
            state = read_json(load_state)
            require(state["batches"][batch_id]["status"] == "APPLIED", "El lote no fue marcado APPLIED")
            require(state.get("last_applied_batch_id") == batch_id, "load_state no apunta al lote recuperado")
            for part in parts:
                actual = spark_fingerprint(spark, isolated_wh / "fact_citas" / f"anio_mes={part}")
                require(actual == expected[part], f"La partición {part} difiere del staging después de reanudar")
            print("[OK] Reanudación completa, particiones correctas, lock liberado y load_state actualizado.")

        real_after = {part: spark_fingerprint(spark, prod_facts / f"anio_mes={part}") for part in parts}
        require(real_after == real_before, "¡El warehouse productivo cambió durante el ensayo!")
        print("[OK] Las particiones productivas quedaron intactas.")
        print("\nCA4 PUBLICACIÓN PASSED: interrupción, protección, recuperación y aislamiento comprobados.")
        print("Nota: el control efectivo de lectores Spark SQL/Superset mediante publishing.lock debe probarse aparte.")
    finally:
        spark.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CA4 de publicación recuperable con warehouse aislado")
    parser.add_argument("--jobs-dir", type=Path, default=Path("/opt/airflow/jobs"))
    parser.add_argument("--config", type=Path, default=Path("/opt/airflow/config/etl_config.json"))
    parser.add_argument("--production-data", type=Path, default=Path("/data/medicitas"))
    args = parser.parse_args()
    try:
        test_ca4_publish(args.jobs_dir, args.config, args.production_data)
    except Exception as exc:
        print(f"CA4 PUBLICACIÓN FAILED: {exc}", file=sys.stderr)
        sys.exit(1)


# Script CLI ejecutable con `python test_ca4_recuperacion_publicacion.py` (evita error de fixture en pytest)
test_ca4_publish.__test__ = False
