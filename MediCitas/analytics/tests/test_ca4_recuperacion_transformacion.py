"""CA4: falla controlada en PySpark a mitad del staging y recuperación.

Uso (dentro de airflow-scheduler):
    python /tmp/test_ca4_recuperacion_transformacion.py \
        --batch-id batch_etl_d1d85153d721a811

La prueba solo LEE el lote y warehouse productivos. Usa DATALAKE_PATH temporal,
reproduce una excepción tras escribir dim_clinica, comprueba que no hay manifiesto
STAGED/VALIDATED ni actualización del load_state, reintenta el job original,
valida y publica en la COPIA temporal. Nunca borra ni edita /data/medicitas.

Este es un fallo de aplicación controlado, no una prueba de pérdida de energía,
fallo de disco ni de apagado abrupto del proceso.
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

# Se ejecuta solo dentro del subproceso que simula el fallo; NO altera archivos.
FAULT_INJECTION = r'''
import os, runpy, sys
from pyspark.sql.readwriter import DataFrameWriter
jobs_dir, batch_id = sys.argv[1:3]
sys.path.insert(0, jobs_dir)
original_parquet = DataFrameWriter.parquet
def fail_after_first_dimension(self, path, *args, **kwargs):
    result = original_parquet(self, path, *args, **kwargs)
    expected = "/staging/" + batch_id + "/dim_clinica"
    if str(path).replace("\\", "/").endswith(expected):
        print("CA4: Interrupción simulada después de escribir dim_clinica", flush=True)
        raise RuntimeError("CA4: Interrupción simulada durante transform_spark")
    return result
DataFrameWriter.parquet = fail_after_first_dimension
sys.argv = [os.path.join(jobs_dir, "transform_spark.py"), "--batch-id", batch_id]
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def ensure(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def read_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)


def run(command: list[str], env: dict[str, str], label: str) -> subprocess.CompletedProcess[str]:
    print("\n$", label, flush=True)
    completed = subprocess.run(command, env=env, text=True, capture_output=True, check=False)
    print("exit_code:", completed.returncode, flush=True)
    # Reducir el ruido de Spark y conservar el error/reporte final.
    out_lines = completed.stdout.strip().splitlines()
    if out_lines:
        print("\n".join(out_lines[-30:]), flush=True)
    if completed.stderr.strip():
        err_lines = completed.stderr.strip().splitlines()
        print("\n".join(err_lines[-14:]), flush=True)
    return completed


def snapshot_control(root: Path) -> dict[str, bytes | None]:
    filenames = ("extract_checkpoint.json", "load_state.json")
    return {
        name: (root / "control" / name).read_bytes()
        if (root / "control" / name).is_file() else None
        for name in filenames
    }


def fingerprint(spark, path: Path) -> dict[str, object]:
    df = spark.read.parquet(str(path))
    rows = sorted(df.toJSON().collect())
    return {"rows": len(rows), "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest()}


def check_warehouse(spark, path: Path) -> dict[str, dict[str, object]]:
    return {name: fingerprint(spark, path / name) for name in ("fact_citas", *DIMENSIONS)}


def test_recovery(jobs_dir: Path, config: Path, production_root: Path, batch_id: str) -> None:
    for name in ("transform_spark.py", "validate_staging.py", "publish_warehouse.py"):
        ensure((jobs_dir / name).is_file(), f"Falta el job {jobs_dir / name}")
    ensure(config.is_file(), "No existe etl_config.json")
    ensure(batch_id and batch_id.isidentifier(), "El batch_id debe contener letras, números y guiones bajos")
    raw_source = production_root / "raw" / batch_id
    prod_wh = production_root / "warehouse"
    ensure((raw_source / "manifest.json").is_file(), f"No existe el lote crudo {raw_source}")
    for name in ("fact_citas", *DIMENSIONS):
        ensure((prod_wh / name).is_dir(), f"Falta el origen de warehouse: {name}")
    ensure(not (production_root / "control" / "publishing.lock").exists(),
           "Hay una publicación real activa. No ejecutar pruebas en paralelo")
    print("CA4: interrupción durante transformación y recuperación controlada")
    print("Lote reutilizado:", batch_id)
    print("Zona productiva (solo lectura):", production_root)
    prod_control_before = snapshot_control(production_root)

    # La copia se hace mientras no hay otras publicaciones. Toda escritura se
    # redirige con DATALAKE_PATH a un directorio temporal separado.
    with tempfile.TemporaryDirectory(prefix="medicitas_ca4_transform_") as tmp:
        root = Path(tmp).resolve()
        ensure(root != production_root.resolve(), "La ruta de prueba es la productiva")
        shutil.copytree(raw_source, root / "raw" / batch_id)
        shutil.copytree(prod_wh, root / "warehouse")
        baseline_control = {"batches": {"baseline": {"status": "APPLIED"}},
                            "last_applied_batch_id": "baseline"}
        write_json(root / "control" / "load_state.json", baseline_control)
        write_json(root / "control" / "extract_checkpoint.json", {"last_batch_id": "baseline"})
        isolated_before = snapshot_control(root)

        env = os.environ.copy()
        env["ETL_CONFIG_PATH"] = str(config)
        env["DATALAKE_PATH"] = str(root)
        # Test con mismo lote ya aplicado: antes/después deben ser equivalentes.
        from pyspark.sql import SparkSession
        spark = (SparkSession.builder.master("local[*]")
                 .appName("MediCitas_CA4_Transform")
                 .config("spark.sql.session.timeZone", "UTC")
                 .config("spark.ui.enabled", "false").getOrCreate())
        spark.sparkContext.setLogLevel("ERROR")
        try:
            before = check_warehouse(spark, root / "warehouse")
        finally:
            spark.stop()

        stage_dir = root / "staging" / batch_id
        failed = run([sys.executable, "-c", FAULT_INJECTION, str(jobs_dir), batch_id],
                     env, "transform_spark.py [falla después de dim_clinica]")
        ensure(failed.returncode != 0, "El fallo simulado debía devolver un código diferente de 0")
        ensure("CA4: Interrupción simulada" in (failed.stdout + failed.stderr),
               "La ejecución no falló por la causa inyectada")
        ensure((stage_dir / "dim_clinica").is_dir(), "No se escribió la primera dimensión")
        ensure(any((stage_dir / "dim_clinica").glob("*.parquet")),
               "La dimensión parcial carece de archivos Parquet")
        ensure(not (stage_dir / "staging_manifest.json").exists(),
               "No debía existir un manifiesto tras una transformación incompleta")
        ensure(snapshot_control(root) == isolated_before,
               "La transformación interrumpida alteró los checkpoints o load_state")
        print("[OK] Falla después de escritura parcial; no hay manifest ni avance de checkpoints")

        rejected = run([sys.executable, str(jobs_dir / "validate_staging.py"),
                        "--batch-id", batch_id], env, "validate_staging.py [staging parcial]")
        ensure(rejected.returncode != 0, "Un staging parcial no debe validarse")
        blocked = run([sys.executable, str(jobs_dir / "publish_warehouse.py"),
                       "--batch-id", batch_id], env, "publish_warehouse.py [sin manifest]")
        ensure(blocked.returncode != 0, "No debe publicarse un staging parcial")
        ensure(snapshot_control(root) == isolated_before,
               "Se alteraron controles tras rechazar un staging incompleto")
        print("[OK] Validación y publicación rechazaron el staging incompleto")

        # Reintentar exactamente el mismo lote con el job sin modificaciones.
        recovered = run([sys.executable, str(jobs_dir / "transform_spark.py"),
                         "--batch-id", batch_id], env, "transform_spark.py [reintento]")
        ensure(recovered.returncode == 0, "El reintento del transformador falló")
        stage_manifest = stage_dir / "staging_manifest.json"
        ensure(stage_manifest.is_file(), "El reintento no generó staging_manifest.json")
        manifest = read_json(stage_manifest)
        ensure(manifest.get("status") == "STAGED", "El manifiesto no quedó STAGED")
        validated = run([sys.executable, str(jobs_dir / "validate_staging.py"),
                         "--batch-id", batch_id], env, "validate_staging.py [reintento]")
        ensure(validated.returncode == 0, "La validación del reintento falló")
        ensure(read_json(stage_manifest).get("validation_status") == "PASSED",
               "No aparece PASSED en el manifiesto validado")
        applied = run([sys.executable, str(jobs_dir / "publish_warehouse.py"),
                       "--batch-id", batch_id], env, "publish_warehouse.py [copia aislada]")
        ensure(applied.returncode == 0, "No pudo publicarse el lote recuperado")
        ensure(not (root / "control" / "publishing.lock").exists(),
               "El publicador dejó un lock activo al terminar")
        state = read_json(root / "control" / "load_state.json")
        ensure(state.get("batches", {}).get(batch_id, {}).get("status") == "APPLIED",
               "No se registró el lote recuperado como APPLIED")

        spark = (SparkSession.builder.master("local[*]")
                 .appName("MediCitas_CA4_Transform_Final")
                 .config("spark.sql.session.timeZone", "UTC")
                 .config("spark.ui.enabled", "false").getOrCreate())
        spark.sparkContext.setLogLevel("ERROR")
        try:
            after = check_warehouse(spark, root / "warehouse")
        finally:
            spark.stop()
        ensure(before == after,
               f"El reintento cambió los datos lógicos del warehouse aislado:\nantes={before}\ndespués={after}")
        print("[OK] Reintento validado y aplicado; hechos y dimensiones sin cambios", flush=True)
        print("Hechos:", json.dumps(after["fact_citas"], ensure_ascii=False), flush=True)

    ensure(snapshot_control(production_root) == prod_control_before,
           "Los checkpoints o load_state productivos se modificaron")
    print("[OK] Controles productivos intactos y directorio temporal limpiado", flush=True)
    print("\nCA4 TRANSFORMACIÓN PASSED: falla parcial, rechazo, reintento y aislamiento comprobados.", flush=True)
    print("Nota: este ensayo simula una excepción tras escribir una dimensión, no un apagado forzoso.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CA4 recuperación de transformación PySpark")
    parser.add_argument("--jobs-dir", type=Path, default=Path("/opt/airflow/jobs"))
    parser.add_argument("--config", type=Path, default=Path("/opt/airflow/config/etl_config.json"))
    parser.add_argument("--production-data", type=Path, default=Path("/data/medicitas"))
    parser.add_argument("--batch-id", required=True)
    args = parser.parse_args()
    try:
        test_recovery(args.jobs_dir, args.config, args.production_data, args.batch_id)
    except Exception as error:
        print(f"CA4 TRANSFORMACIÓN FAILED: {error}", file=sys.stderr, flush=True)
        sys.exit(1)


# Script CLI ejecutable con `python test_ca4_recuperacion_transformacion.py` (evita error de fixture en pytest)
test_recovery.__test__ = False
