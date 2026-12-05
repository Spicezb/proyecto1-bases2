"""CA5 / SCD2: historia de profesional, claves de hechos e idempotencia.

Prueba de integracion en un datalake TEMPORAL: no escribe en /data/medicitas.
Parte de un lote incremental real y el warehouse publicado. Inyecta un
cambio descriptivo en un profesional y una nueva cita posterior al cambio;
comprueba la version historica, la nueva, las referencias de hechos y el
reprocesamiento sin duplicados ni versiones adicionales.

Uso en airflow-scheduler:
  python /tmp/test_ca5_scd2_profesional.py --batch-id batch_etl_d1d85153d721a811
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

DIMS = ("dim_clinica", "dim_servicio", "dim_profesional", "dim_fecha")
JOBS = ("validate_raw.py", "transform_spark.py", "validate_staging.py", "publish_warehouse.py")


def ensure(condition, detail):
    if not condition:
        raise AssertionError(detail)


def read_json(path):
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")


def read_jsonl(path):
    with path.open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path, rows):
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def controls(root):
    return {n: (root / "control" / n).read_bytes() if (root / "control" / n).exists() else None
            for n in ("extract_checkpoint.json", "load_state.json")}


def spark_session(tag):
    from pyspark.sql import SparkSession
    spark = (SparkSession.builder.master("local[*]").appName(tag)
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.sql.shuffle.partitions", "4")
             .config("spark.ui.enabled", "false").getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    return spark


def fingerprint(df):
    data = sorted(df.toJSON().collect())
    return {"rows": len(data), "sha256": hashlib.sha256("\n".join(data).encode("utf-8")).hexdigest()}


def all_fingerprints(spark, root):
    return {name: fingerprint(spark.read.parquet(str(root / name)))
            for name in ("fact_citas", *DIMS)}


def invoke(jobs, job, batch, env):
    cmd = [sys.executable, str(jobs / job), "--batch-id", batch]
    print(f"\n$ {job} --batch-id {batch}", flush=True)
    result = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if result.stdout.strip():
        print("\n".join(result.stdout.strip().splitlines()[-20:]), flush=True)
    if result.stderr.strip():
        print("\n".join(result.stderr.strip().splitlines()[-8:]), flush=True)
    ensure(result.returncode == 0, f"{job} fallo: exit_code={result.returncode}")


def unique_row(df, condition, name):
    rows = df.filter(condition).collect()
    ensure(len(rows) == 1, f"Se esperaba una fila para {name}, encontradas={len(rows)}")
    return rows[0].asDict(recursive=True)


def run(jobs, config, production, batch, appt_id):
    from pyspark.sql import functions as F

    for job in JOBS:
        ensure((jobs / job).is_file(), f"Falta job: {jobs / job}")
    ensure(config.is_file(), f"No existe config: {config}")
    ensure(batch.replace("_", "").isalnum(), "batch-id invalido")
    ensure((production / "raw" / batch / "manifest.json").is_file(), "Lote raw no disponible")
    ensure(not (production / "control" / "publishing.lock").exists(),
           "Hay una publicacion productiva activa. No ejecutar simultaneamente.")
    for tbl in ("fact_citas", *DIMS):
        ensure((production / "warehouse" / tbl).is_dir(), f"Falta warehouse/{tbl}")

    print("CA5: SCD Tipo 2 de profesionales + historial de hechos", flush=True)
    print("Warehouse productivo: SOLO LECTURA", production, flush=True)
    before_controls = controls(production)
    with tempfile.TemporaryDirectory(prefix="medicitas_ca5_scd2_") as tmp:
        root = Path(tmp).resolve()
        ensure(root != production.resolve(), "El directorio temporal no esta aislado")
        shutil.copytree(production / "raw" / batch, root / "raw" / batch)
        shutil.copytree(production / "warehouse", root / "warehouse")
        write_json(root / "control" / "load_state.json", {"batches": {}})
        write_json(root / "control" / "extract_checkpoint.json", {"last_batch_id": "baseline"})
        isolated_controls = controls(root)

        raw_appts_path = root / "raw" / batch / "appointments.jsonl"
        raw_profs_path = root / "raw" / batch / "professionals.jsonl"
        raw_appts = read_jsonl(raw_appts_path)
        source = [r for r in raw_appts if int(r.get("appointment_id") or 0) == appt_id]
        ensure(len(source) == 1, f"La cita {appt_id} no aparece una sola vez en el raw")
        original = source[0]
        clinic = int(original["clinic_id"])
        prof_id = int(original["clinic_professional_id"])
        raw_profs = read_jsonl(raw_profs_path)
        matches = [r for r in raw_profs
                   if int(r.get("clinic_id") or -1) == clinic
                   and int(r.get("clinic_professional_id") or -1) == prof_id]
        ensure(len(matches) == 1, "No se encontro exactamente un profesional asociado")
        source_prof = matches[0]
        old_label = source_prof.get("primary_specialty_name") or "Sin especialidad"
        new_label = old_label + " [CA5 SCD2]"

        spark = spark_session("CA5_SCD2_Baseline")
        try:
            base = all_fingerprints(spark, root / "warehouse")
            facts = spark.read.parquet(str(root / "warehouse" / "fact_citas"))
            old_fact = unique_row(
                facts, (F.col("clinic_id") == clinic) & (F.col("appointment_id") == appt_id),
                "cita original")
            mx = facts.agg(F.max("appointment_id").alias("mx")).first()["mx"]
            ensure(mx is not None and int(mx) < 2_000_000_000 - 20000, "ID fuera de rango")
            new_appt_id = int(mx) + 20001
            dp = spark.read.parquet(str(root / "warehouse" / "dim_profesional"))
            old_prof = unique_row(
                dp, (F.col("clinic_id") == clinic)
                & (F.col("clinic_professional_id") == prof_id) & F.col("is_current"),
                "profesional vigente")
            ensure(old_fact["profesional_sk"] == old_prof["profesional_sk"],
                   "La cita de referencia no apunta al profesional vigente original")
            ensure(str(old_prof["primary_specialty_name"]) == str(old_label).strip(),
                   "La especialidad raw y warehouse no coinciden para la referencia")
            ensure(str(old_prof["valid_from"]) < "2027-02-01", 
                   "La vigencia productiva comienza despues de la fecha de prueba; adaptar fechas")
        finally:
            spark.stop()

        # Se toma un cambio posterior a la vigencia original y una cita creada despues.
        # Ambas fechas caen dentro de dim_fecha (2024-2028).
        source_prof["primary_specialty_name"] = new_label
        source_prof["updated_at"] = "2027-02-01T00:00:00+00:00"
        write_jsonl(raw_profs_path, raw_profs)
        synthetic = dict(original)
        synthetic.update({
            "appointment_id": new_appt_id,
            "previous_appointment_id": None,
            "version": 1,
            "appointment_status_id": 1,
            "status_name": "reservada",
            "created_at": "2027-02-02T10:00:00+00:00",
            "updated_at": "2027-02-02T10:00:00+00:00",
            "scheduled_start_at": "2027-02-03T10:00:00+00:00",
            "scheduled_end_at": "2027-02-03T10:30:00+00:00",
            "is_blocked": False,
        })
        raw_appts.append(synthetic)
        write_jsonl(raw_appts_path, raw_appts)
        manifest_path = root / "raw" / batch / "manifest.json"
        manifest = read_json(manifest_path)
        ensure(manifest["status"] == "READY", "El lote no esta READY")
        manifest["row_counts"]["appointments"] = len(raw_appts)
        write_json(manifest_path, manifest)
        print(f"[INYECCION] Profesional {(clinic, prof_id)}: {old_label!r} -> {new_label!r}", flush=True)
        print(f"[INYECCION] Cita nueva {new_appt_id}, creada despues del cambio SCD2", flush=True)

        env = os.environ.copy()
        env["ETL_CONFIG_PATH"] = str(config)
        env["DATALAKE_PATH"] = str(root)
        invoke(jobs, "validate_raw.py", batch, env)
        invoke(jobs, "transform_spark.py", batch, env)
        staged = read_json(root / "staging" / batch / "staging_manifest.json")
        ensure(staged["metrics"]["scd2_new_versions"] == 1,
               "Se esperaba exactamente una version SCD2 nueva")
        ensure(staged["metrics"]["rejected_count"] == 0,
               "No se esperaban registros invalidos")
        ensure(staged["metrics"]["valid_count"] == len(raw_appts),
               "No se conservaron todas las citas validas")

        spark = spark_session("CA5_SCD2_Staging")
        try:
            dp = spark.read.parquet(str(root / "staging" / batch / "dim_profesional"))
            selected = dp.filter((F.col("clinic_id") == clinic)
                                 & (F.col("clinic_professional_id") == prof_id))
            ensure(selected.count() == 2, "Se esperaban dos versiones para el profesional")
            old = unique_row(selected, F.col("profesional_sk") == old_prof["profesional_sk"],
                             "version historica")
            new = unique_row(selected, F.col("is_current"), "nueva version vigente")
            ensure(old["version_num"] == old_prof["version_num"], "Se cambio version historica")
            ensure(old["is_current"] is False and old["valid_to"] is not None,
                   "Version historica debe estar cerrada")
            ensure(new["version_num"] == old["version_num"] + 1,
                   "Nueva version_num incorrecta")
            ensure(new["profesional_sk"] != old["profesional_sk"],
                   "La clave sustituta no cambio")
            ensure(new["valid_from"] == old["valid_to"], "Vigencias no contiguas")
            ensure(new["valid_to"] is None and new["is_current"] is True,
                   "La nueva version no quedo vigente")
            ensure(new["primary_specialty_name"] == new_label,
                   "No se guardo el atributo actualizado")
            ensure(dp.count() == base["dim_profesional"]["rows"] + 1,
                   "La dimension debe tener solo una fila adicional")
            staged_facts = spark.read.parquet(str(root / "staging" / batch / "fact_citas"))
            sf_old = unique_row(staged_facts, (F.col("clinic_id") == clinic)
                                & (F.col("appointment_id") == appt_id), "cita antigua en staging")
            sf_new = unique_row(staged_facts, (F.col("clinic_id") == clinic)
                                & (F.col("appointment_id") == new_appt_id), "cita nueva en staging")
            ensure(sf_old["profesional_sk"] == old["profesional_sk"],
                   "Cita historica perdio su FK profesional_sk original")
            ensure(sf_new["profesional_sk"] == new["profesional_sk"],
                   "Cita posterior no referencia nueva version SCD2")
        finally:
            spark.stop()
        print("[OK] Historial SCD2: version anterior cerrada, nueva vigente, sin solape", flush=True)
        print("[OK] Cita historica conserva su SK; nueva cita usa la nueva version", flush=True)
        invoke(jobs, "validate_staging.py", batch, env)
        ensure(controls(root) == isolated_controls,
               "Checkpoint/load_state avanzaron antes de publicar")
        invoke(jobs, "publish_warehouse.py", batch, env)

        spark = spark_session("CA5_SCD2_Publicado")
        try:
            new_snapshot = all_fingerprints(spark, root / "warehouse")
            all_facts = spark.read.parquet(str(root / "warehouse" / "fact_citas"))
            ensure(all_facts.count() == base["fact_citas"]["rows"] + 1,
                   "La cantidad de hechos publicados es incorrecta")
            dup = (all_facts.groupBy("clinic_id", "appointment_id").count()
                   .filter(F.col("count") > 1).count())
            ensure(dup == 0, "Se introdujeron hechos duplicados")
            untouched = fingerprint(all_facts.filter(F.col("appointment_id") != new_appt_id))
            ensure(untouched == base["fact_citas"],
                   "Cambios inesperados en hechos anteriores")
            for name in ("dim_clinica", "dim_servicio", "dim_fecha"):
                ensure(new_snapshot[name] == base[name], f"Cambio inesperado de {name}")
            dp = spark.read.parquet(str(root / "warehouse" / "dim_profesional"))
            ensure(dp.count() == base["dim_profesional"]["rows"] + 1,
                   "Total de versiones SCD2 incorrecto")
        finally:
            spark.stop()
        ensure(read_json(root / "control" / "load_state.json")
               .get("batches", {}).get(batch, {}).get("status") == "APPLIED",
               "El lote no quedo APPLIED")
        ensure(not (root / "control" / "publishing.lock").exists(),
               "El bloqueo de publicacion no fue liberado")
        print("[OK] Warehouse aislado: una dimension historica nueva y una cita nueva", flush=True)

        # Idempotencia SCD2: al repetir identico snapshot NO se agrega version_num.
        invoke(jobs, "transform_spark.py", batch, env)
        repeat_manifest = read_json(root / "staging" / batch / "staging_manifest.json")
        ensure(repeat_manifest["metrics"]["scd2_new_versions"] == 0,
               "El reintento creo versiones SCD2 adicionales")
        invoke(jobs, "validate_staging.py", batch, env)
        invoke(jobs, "publish_warehouse.py", batch, env)
        spark = spark_session("CA5_SCD2_Repeticion")
        try:
            repeated = all_fingerprints(spark, root / "warehouse")
        finally:
            spark.stop()
        ensure(repeated == new_snapshot,
               "El segundo procesamiento altero los hechos o dimensiones")
        print("[OK] Repeticion: 0 versiones nuevas; hechos y dimensiones identicos", flush=True)

    ensure(controls(production) == before_controls, "Se modificaron controles de produccion")
    print("[OK] Controles productivos intactos; directorio temporal eliminado", flush=True)
    print("\nCA5 SCD2 PASSED: historial, referencias temporales e idempotencia verificados.", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="CA5: SCD2 profesional, integridad historica y reintento")
    p.add_argument("--jobs-dir", type=Path, default=Path("/opt/airflow/jobs"))
    p.add_argument("--config", type=Path, default=Path("/opt/airflow/config/etl_config.json"))
    p.add_argument("--production-data", type=Path, default=Path("/data/medicitas"))
    p.add_argument("--batch-id", default="batch_etl_d1d85153d721a811")
    p.add_argument("--appointment-id", type=int, default=70)
    opts = p.parse_args()
    try:
        run(opts.jobs_dir, opts.config, opts.production_data, opts.batch_id, opts.appointment_id)
    except Exception as exc:
        print("\nCA5 SCD2 FAILED:", exc, file=sys.stderr, flush=True)
        sys.exit(1)
