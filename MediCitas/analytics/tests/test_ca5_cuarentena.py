"""CA5: prueba end-to-end de calidad y cuarentena para MediCitas OLAP.

Parte de un lote incremental REAL ya extraido (por defecto el que contiene la
cita 70) y una copia del warehouse. En un directorio temporal aislado inyecta:
  - Una cita sintetica VALIDA y nueva, que debe publicarse.
  - Cuatro citas sinteticas INVALIDAS, con una causa principal por fila.
Comprueba validacion raw, metricas, motivos en Parquet de cuarentena, staging,
publicacion y no contaminacion del warehouse. No escribe en /data/medicitas.

Ejecutar DENTRO del contenedor airflow-scheduler:
  python /tmp/test_ca5_cuarentena.py --batch-id batch_etl_d1d85153d721a811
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
from pathlib import Path

DIMENSIONS = ("dim_clinica", "dim_servicio", "dim_profesional", "dim_fecha")
JOBS = ("validate_raw.py", "transform_spark.py", "validate_staging.py", "publish_warehouse.py")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def read_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, content: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(content, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def controls(root: Path) -> dict[str, bytes | None]:
    return {
        name: (root / "control" / name).read_bytes()
        if (root / "control" / name).exists() else None
        for name in ("extract_checkpoint.json", "load_state.json")
    }


def spark_session(name: str):
    # Importacion tardia: permite ejecutar --help sin importar pyspark.
    from pyspark.sql import SparkSession
    spark = (
        SparkSession.builder.master("local[*]")
        .appName(name)
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    return spark


def fingerprint(df) -> dict:
    entries = sorted(df.toJSON().collect())
    return {
        "rows": len(entries),
        "sha256": hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest(),
    }


def warehouse_fingerprints(spark, path: Path) -> dict:
    return {
        name: fingerprint(spark.read.parquet(str(path / name)))
        for name in ("fact_citas", *DIMENSIONS)
    }


def run_job(jobs_dir: Path, job: str, batch_id: str, env: dict) -> None:
    command = [sys.executable, str(jobs_dir / job), "--batch-id", batch_id]
    print(f"\n$ {job} --batch-id {batch_id}", flush=True)
    proc = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    if proc.stdout.strip():
        print("\n".join(proc.stdout.strip().splitlines()[-25:]), flush=True)
    if proc.stderr.strip():
        print("\n".join(proc.stderr.strip().splitlines()[-10:]), flush=True)
    check(proc.returncode == 0, f"{job} retorno exit_code={proc.returncode}")


def inject_rows(raw_dir: Path, original_id: int, base_new_id: int) -> dict[int, str]:
    filename = raw_dir / "appointments.jsonl"
    with filename.open("r", encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    original = [r for r in rows if int(r.get("appointment_id") or 0) == original_id]
    check(len(original) == 1,
          f"Se esperaba exactamente una cita de referencia {original_id} en raw; hay {len(original)}")
    source = original[0]
    check(source.get("clinic_id") is not None, "Falta clinic_id en cita referencia")
    check(source.get("scheduled_start_at") and source.get("scheduled_end_at"),
          "La cita referencia no tiene fechas de inicio/fin")

    # Una cita NUEVA valida debe pasar el ETL completo.
    valid = dict(source, appointment_id=base_new_id, version=1)

    # Cuatro citas nuevas invalidas, cada una con una causa independiente.
    invalid_cases = {
        base_new_id + 1: ("version_invalida", {"version": 0}),
        base_new_id + 2: ("estado_invalido", {"status_name": "estado_que_no_existe"}),
        base_new_id + 3: ("rango_temporal_invalido", {"scheduled_end_at": source["scheduled_start_at"]}),
        base_new_id + 4: ("clinic_professional_id_nulo", {"clinic_professional_id": None}),
    }
    additions = [valid]
    for appointment_id, (_, mutations) in invalid_cases.items():
        row = dict(source, appointment_id=appointment_id, version=1)
        row.update(mutations)
        additions.append(row)
    rows.extend(additions)

    # Mantener coherente el conteo raw (validate_raw lo verifica).
    with filename.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    manifest_file = raw_dir / "manifest.json"
    manifest = read_json(manifest_file)
    check(manifest.get("status") == "READY", "El lote de entrada no esta READY")
    manifest["row_counts"]["appointments"] = len(rows)
    write_json(manifest_file, manifest)
    print(f"[INYECCION] {len(rows)} filas raw: "
          f"{len(rows) - 5} originales, 1 nueva valida y 4 invalidas", flush=True)
    print("[INYECCION] IDs invalidos y causa esperada:", invalid_cases, flush=True)
    return {key: cause for key, (cause, _) in invalid_cases.items()}


def test_ca5(jobs_dir: Path, config: Path, prod: Path, batch_id: str,
             original_id: int) -> None:
    check(config.is_file(), f"Configuracion inexistente: {config}")
    for job in JOBS:
        check((jobs_dir / job).is_file(), f"Falta job {job}")
    check(batch_id and batch_id.replace("_", "").isalnum(), "--batch-id invalido")
    src_raw = prod / "raw" / batch_id
    src_wh = prod / "warehouse"
    check((src_raw / "manifest.json").is_file(), f"No existe raw/{batch_id}")
    for table in ("fact_citas", *DIMENSIONS):
        check((src_wh / table).is_dir(), f"No existe warehouse/{table}")
    check(not (prod / "control" / "publishing.lock").exists(),
          "Publicacion productiva activa; no ejecutar prueba en paralelo")

    prod_controls_before = controls(prod)
    print("CA5: cuarentena de registros invalidos y continuidad de validos", flush=True)
    print("Datos productivos (SOLO LECTURA):", prod, flush=True)
    with tempfile.TemporaryDirectory(prefix="medicitas_ca5_quarantine_") as tmp:
        root = Path(tmp).resolve()
        check(root != prod.resolve(), "Directorio de pruebas NO aislado")
        shutil.copytree(src_raw, root / "raw" / batch_id)
        shutil.copytree(src_wh, root / "warehouse")
        write_json(root / "control" / "load_state.json", {"batches": {}})
        write_json(root / "control" / "extract_checkpoint.json", {"last_batch_id": "baseline"})
        isolated_control_before = controls(root)

        spark = spark_session("CA5_Quality_Baseline")
        try:
            baseline = warehouse_fingerprints(spark, root / "warehouse")
            max_id = spark.read.parquet(str(root / "warehouse" / "fact_citas")) \
                          .agg({"appointment_id": "max"}).first()[0]
        finally:
            spark.stop()
        check(max_id is not None and max_id < 2_000_000_000,
              "IDs de cita fuera de rango para la inyeccion")
        new_id = max_id + 10001
        invalid_reasons = inject_rows(root / "raw" / batch_id, original_id, new_id)

        env = os.environ.copy()
        env["ETL_CONFIG_PATH"] = str(config)
        env["DATALAKE_PATH"] = str(root)
        run_job(jobs_dir, "validate_raw.py", batch_id, env)
        run_job(jobs_dir, "transform_spark.py", batch_id, env)

        stage = root / "staging" / batch_id
        manifest = read_json(stage / "staging_manifest.json")
        metrics = manifest.get("metrics", {})
        check(metrics.get("read_count") == 6,
              f"Se esperaban 6 filas raw (1 original + 5 inyectadas), obtuvo {metrics}")
        check(metrics.get("valid_count") == 2,
              f"Se esperaban 2 validas (original + nueva), obtuvo {metrics}")
        check(metrics.get("rejected_count") == 4,
              f"Se esperaban 4 rechazadas, obtuvo {metrics}")
        q_path = root / "quarantine" / batch_id / "rejected_appointments"
        check(q_path.is_dir(), f"No se creo cuarentena Parquet: {q_path}")

        spark = spark_session("CA5_Quality_Quarantine")
        try:
            from pyspark.sql import functions as F
            quarantine = spark.read.parquet(str(q_path))
            rejected = {int(row["appointment_id"]): row["rejection_reason"]
                        for row in quarantine.select("appointment_id", "rejection_reason").collect()}
            check(len(rejected) == 4 and set(rejected) == set(invalid_reasons),
                  f"La cuarentena no contiene exactamente los IDs esperados: {rejected}")
            for appt_id, reason in invalid_reasons.items():
                check(reason in rejected[appt_id].split("; "),
                      f"ID {appt_id}: se esperaba '{reason}', obtuvo '{rejected[appt_id]}'")
            staged_facts = spark.read.parquet(str(stage / "fact_citas"))
            check(staged_facts.filter(F.col("appointment_id") == new_id).count() == 1,
                  "La cita valida nueva no llego al staging")
            check(staged_facts.filter(F.col("appointment_id").isin(*invalid_reasons)).count() == 0,
                  "Una cita invalida llego al staging")
        finally:
            spark.stop()
        print("[OK] Cuarentena Parquet: 4 filas, motivos correctos; cita valida sigue a staging", flush=True)
        print("[OK] Metricas del lote:", metrics, flush=True)

        run_job(jobs_dir, "validate_staging.py", batch_id, env)
        check(controls(root) == isolated_control_before,
              "Transformacion/validacion adelantaron checkpoints")
        run_job(jobs_dir, "publish_warehouse.py", batch_id, env)

        spark = spark_session("CA5_Quality_Final")
        try:
            from pyspark.sql import functions as F
            all_facts = spark.read.parquet(str(root / "warehouse" / "fact_citas"))
            count = all_facts.count()
            dup = all_facts.groupBy("clinic_id", "appointment_id").count() \
                           .filter(F.col("count") > 1).count()
            invalid_published = all_facts.filter(F.col("appointment_id").isin(*invalid_reasons)).count()
            synthetic_valid_count = all_facts.filter(F.col("appointment_id") == new_id).count()
            original_facts = fingerprint(all_facts.filter(F.col("appointment_id") != new_id))
            final_snapshot = warehouse_fingerprints(spark, root / "warehouse")
        finally:
            spark.stop()
        check(count == baseline["fact_citas"]["rows"] + 1,
              f"Total de hechos inesperado: {count}")
        check(synthetic_valid_count == 1, "La cita valida sintetica no se publico")
        check(invalid_published == 0, "Se publicaron registros invalidos")
        check(dup == 0, f"Se encontraron {dup} claves duplicadas")
        check(original_facts == baseline["fact_citas"],
              "Se modificaron hechos existentes al publicar el lote mixto")
        for dim in DIMENSIONS:
            check(final_snapshot[dim] == baseline[dim], f"Se modifico la dimension {dim}")
        check(read_json(root / "control" / "load_state.json")
              .get("batches", {}).get(batch_id, {}).get("status") == "APPLIED",
              "El lote no quedo APPLIED")
        check(not (root / "control" / "publishing.lock").exists(),
              "La publicacion no libero el lock")
        print(f"[OK] Warehouse aislado: {count} hechos "
              f"({baseline['fact_citas']['rows']} originales + 1 valido nuevo), 0 duplicados", flush=True)
        print("[OK] Ningun registro en cuarentena fue publicado; dimensiones sin cambios", flush=True)

    check(controls(prod) == prod_controls_before,
          "Se modificaron controles de produccion")
    print("[OK] Controles productivos intactos; directorio temporal eliminado", flush=True)
    print("\nCA5 CUARENTENA PASSED: invalidos aislados con motivo, validos publicados, "
          "sin duplicados ni cambios productivos.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CA5 calidad y cuarentena del ETL")
    parser.add_argument("--jobs-dir", type=Path, default=Path("/opt/airflow/jobs"))
    parser.add_argument("--config", type=Path, default=Path("/opt/airflow/config/etl_config.json"))
    parser.add_argument("--production-data", type=Path, default=Path("/data/medicitas"))
    parser.add_argument("--batch-id", default="batch_etl_d1d85153d721a811")
    parser.add_argument("--appointment-id", type=int, default=70)
    a = parser.parse_args()
    try:
        test_ca5(a.jobs_dir, a.config, a.production_data, a.batch_id, a.appointment_id)
    except Exception as e:
        print(f"\nCA5 CUARENTENA FAILED: {e}", file=sys.stderr, flush=True)
        sys.exit(1)


# Script CLI ejecutable con `python test_ca5_cuarentena.py` (evita error de fixture en pytest)
test_ca5.__test__ = False
