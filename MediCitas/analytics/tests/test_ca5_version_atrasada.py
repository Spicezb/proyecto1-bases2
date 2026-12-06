"""CA5: una cita antigua no debe reemplazar una version mas nueva ya publicada.

Ejemplo: cita 70 de clinica 1, version 2 cancelada en el warehouse.
Se crea en una zona TEMPORAL una version 1 reservada con updated_at
artificialmente posterior para demostrar que el criterio principal es version.

Uso dentro de airflow-scheduler:
    python /tmp/test_ca5_version_atrasada.py --batch-id batch_etl_d1d85153d721a811

Solo LEE /data/medicitas; copia el lote y el warehouse a un directorio
TemporalDirectory y ejecuta validacion, transformacion y publicacion alli.
Requiere una cita con version >= 2 en el warehouse productivo.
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


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)


def controls(root: Path) -> dict[str, bytes | None]:
    return {
        name: (root / "control" / name).read_bytes()
        if (root / "control" / name).is_file() else None
        for name in ("extract_checkpoint.json", "load_state.json")
    }


def read_fingerprint(spark, path: Path) -> dict:
    df = spark.read.parquet(str(path))
    values = sorted(df.toJSON().collect())
    return {"rows": len(values), "sha256": hashlib.sha256("\n".join(values).encode()).hexdigest()}


def warehouse_snapshot(spark, root: Path) -> dict:
    return {
        name: read_fingerprint(spark, root / name)
        for name in ("fact_citas", *DIMENSIONS)
    }


def cited_fact(spark, root: Path, clinic_id: int, appointment_id: int) -> dict:
    from pyspark.sql import functions as F
    facts = spark.read.parquet(str(root / "fact_citas"))
    rows = [row.asDict(recursive=True) for row in facts.filter(
        (F.col("clinic_id") == clinic_id) & (F.col("appointment_id") == appointment_id)
    ).collect()]
    check(len(rows) == 1, f"La cita {appointment_id} tiene {len(rows)} hechos; se esperaba 1")
    return rows[0]


def duplicate_count(spark, root: Path) -> int:
    from pyspark.sql import functions as F
    facts = spark.read.parquet(str(root / "fact_citas"))
    return facts.groupBy("clinic_id", "appointment_id").count().filter(F.col("count") > 1).count()


def spark_session(title: str):
    from pyspark.sql import SparkSession
    session = (SparkSession.builder.master("local[*]")
               .appName(title)
               .config("spark.sql.session.timeZone", "UTC")
               .config("spark.ui.enabled", "false")
               .getOrCreate())
    session.sparkContext.setLogLevel("ERROR")
    return session


def execute(jobs_dir: Path, script: str, batch_id: str, env: dict) -> None:
    command = [sys.executable, str(jobs_dir / script), "--batch-id", batch_id]
    print(f"\n$ {script} --batch-id {batch_id}", flush=True)
    proc = subprocess.run(command, env=env, text=True, capture_output=True, check=False)
    if proc.stdout.strip():
        print("\n".join(proc.stdout.strip().splitlines()[-22:]), flush=True)
    if proc.stderr.strip():
        print("\n".join(proc.stderr.strip().splitlines()[-8:]), flush=True)
    check(proc.returncode == 0, f"Falló {script} (exit_code={proc.returncode})")


def inject_stale_record(raw_file: Path, clinic_id: int, appointment_id: int, published_version: int) -> dict:
    with raw_file.open(encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    matches = [r for r in rows if r.get("clinic_id") == clinic_id and r.get("appointment_id") == appointment_id]
    check(len(matches) == 1,
          f"El lote debe incluir exactamente una fila de la cita {appointment_id}; encontró {len(matches)}")
    stale = matches[0]
    check(published_version >= 2, "Se necesita una version publicada >= 2 para inyectar una antigua")
    stale["version"] = published_version - 1
    # Generar un cambio de estado visible y VALIDO que no se debe aceptar.
    stale["appointment_status_id"] = 1
    stale["status_name"] = "reservada"
    # Fecha mas reciente a proposito: una implementacion incorrecta que priorice
    # updated_at en vez de version sobreescribiria la cita publicada.
    stale["updated_at"] = "2099-01-01T00:00:00+00:00"
    with raw_file.open("w", encoding="utf-8", newline="\n") as handle:
        for item in rows:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    return stale


def test_ca5(jobs_dir: Path, config: Path, prod: Path, batch_id: str,
             clinic_id: int, appointment_id: int) -> None:
    check(config.is_file(), f"No existe config: {config}")
    for job in JOBS:
        check((jobs_dir / job).is_file(), f"No existe job: {jobs_dir / job}")
    check(batch_id and batch_id.replace("_", "").isalnum(), "batch-id invalido")
    raw_source = prod / "raw" / batch_id
    check((raw_source / "manifest.json").is_file(), "No existe el lote original en raw")
    wh_prod = prod / "warehouse"
    for name in ("fact_citas", *DIMENSIONS):
        check((wh_prod / name).is_dir(), f"Falta {name} en warehouse")
    check(not (prod / "control" / "publishing.lock").exists(),
          "Hay una publicacion en curso. No ejecutar la prueba ahora")
    prod_control_before = controls(prod)

    print("CA5: version atrasada frente a version actual (cita 70)", flush=True)
    print("Origen productivo en SOLO LECTURA:", prod, flush=True)
    with tempfile.TemporaryDirectory(prefix="medicitas_ca5_stale_") as temp_dir:
        root = Path(temp_dir).resolve()
        check(root != prod.resolve(), "Ruta aislada incorrecta")
        shutil.copytree(raw_source, root / "raw" / batch_id)
        shutil.copytree(wh_prod, root / "warehouse")
        save_json(root / "control" / "load_state.json", {"batches": {}})
        save_json(root / "control" / "extract_checkpoint.json", {"last_batch_id": "baseline"})
        isolated_controls_before = controls(root)

        spark = spark_session("CA5_Baseline")
        try:
            baseline = warehouse_snapshot(spark, root / "warehouse")
            current = cited_fact(spark, root / "warehouse", clinic_id, appointment_id)
            check(duplicate_count(spark, root / "warehouse") == 0, "Ya habia duplicados en baseline")
        finally:
            spark.stop()
        print("[BASELINE] Cita publicada:",
              {k: str(current[k]) for k in ("clinic_id", "appointment_id", "version", "status_name", "updated_at")},
              flush=True)
        print("[BASELINE] Hechos:", baseline["fact_citas"], flush=True)
        check(int(current["version"]) >= 2, "La cita publicada aun no esta en version >= 2")
        stale = inject_stale_record(root / "raw" / batch_id / "appointments.jsonl",
                                    clinic_id, appointment_id, int(current["version"]))
        check(stale["status_name"] != current["status_name"],
              "El estado antiguo debe ser distinto al publicado para verificar el cambio")
        print("[INYECCION] Version obsoleta:",
              {k: str(stale[k]) for k in ("clinic_id", "appointment_id", "version", "status_name", "updated_at")},
              flush=True)
        env = os.environ.copy()
        env["ETL_CONFIG_PATH"] = str(config)
        env["DATALAKE_PATH"] = str(root)

        execute(jobs_dir, "validate_raw.py", batch_id, env)
        execute(jobs_dir, "transform_spark.py", batch_id, env)
        manifest = load_json(root / "staging" / batch_id / "staging_manifest.json")
        check(manifest["metrics"]["valid_count"] == 1, "La cita obsoleta fue rechazada por calidad; no se probo precedencia")
        check(manifest["metrics"]["rejected_count"] == 0, "Una version antigua valida no debe ir a cuarentena")

        spark = spark_session("CA5_Staging")
        try:
            stage_fact = cited_fact(spark, root / "staging" / batch_id, clinic_id, appointment_id)
        finally:
            spark.stop()
        check(stage_fact == current,
              f"CA5 FALLIDO: el staging reemplazo la cita mas nueva!\nactual={current}\nstaging={stage_fact}")
        print("[OK] El staging conservo version", stage_fact["version"],
              "y estado", stage_fact["status_name"], flush=True)

        execute(jobs_dir, "validate_staging.py", batch_id, env)
        check(controls(root) == isolated_controls_before,
              "Una validacion o transformacion avanzo checkpoint/load_state")
        execute(jobs_dir, "publish_warehouse.py", batch_id, env)

        spark = spark_session("CA5_Verificacion")
        try:
            after = warehouse_snapshot(spark, root / "warehouse")
            final = cited_fact(spark, root / "warehouse", clinic_id, appointment_id)
            dup = duplicate_count(spark, root / "warehouse")
        finally:
            spark.stop()
        check(final == current,
              f"La version antigua cambio la cita publicada\nAntes={current}\nDespues={final}")
        check(after == baseline,
              f"El lote obsoleto modifico el warehouse logico\nAntes={baseline}\nDespues={after}")
        check(dup == 0, f"Hay {dup} claves duplicadas")
        check(not (root / "control" / "publishing.lock").exists(), "Lock no liberado")
        check(load_json(root / "control" / "load_state.json")
              .get("batches", {}).get(batch_id, {}).get("status") == "APPLIED",
              "La publicacion aislada no quedo APPLIED")
        print("[OK] Publicacion de lote antiguo no altero hechos ni dimensiones", flush=True)
        print("[OK] 60 hechos esperados de baseline:", after["fact_citas"]["rows"],
              "| Duplicados:", dup, flush=True)
        print("[OK] SHA256 fact_citas:", after["fact_citas"]["sha256"], flush=True)

    check(controls(prod) == prod_control_before, "Se alteraron controles productivos")
    print("[OK] Control productivo sin modificaciones; temporal eliminado", flush=True)
    print("\nCA5 VERSION ATRASADA PASSED: la version mayor prevalece sobre un updated_at mas reciente.",
          flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CA5 prueba de versiones atrasadas")
    parser.add_argument("--jobs-dir", type=Path, default=Path("/opt/airflow/jobs"))
    parser.add_argument("--config", type=Path, default=Path("/opt/airflow/config/etl_config.json"))
    parser.add_argument("--production-data", type=Path, default=Path("/data/medicitas"))
    parser.add_argument("--batch-id", default="batch_etl_d1d85153d721a811")
    parser.add_argument("--clinic-id", type=int, default=1)
    parser.add_argument("--appointment-id", type=int, default=70)
    options = parser.parse_args()
    try:
        test_ca5(options.jobs_dir, options.config, options.production_data,
                 options.batch_id, options.clinic_id, options.appointment_id)
    except Exception as exc:
        print(f"\nCA5 VERSION ATRASADA FAILED: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)


# Script CLI ejecutable con `python test_ca5_version_atrasada.py` (evita error de fixture en pytest)
test_ca5.__test__ = False
