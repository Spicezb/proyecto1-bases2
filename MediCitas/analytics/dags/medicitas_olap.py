"""Airflow E2-6: extracción -> validación -> PySpark -> validación -> publicación.

Modos manuales en dag_run.conf:
  {}                           -> initial (sin checkpoint) o incremental
  {"mode": "incremental"}       -> solo nuevos cambios
  {"mode": "initial"}           -> carga histórica inicial
  {"mode": "reprocess", "start_date": "2026-11-01T00:00:00+00:00",
   "end_date": "2026-12-01T00:00:00+00:00"}  -> reprocesa ventana

No crea tablas Hive ni dashboards; esos pertenecen a la integración de Xavier.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from airflow import DAG
from airflow.operators.python import PythonOperator

JOBS_DIR = Path("/opt/airflow/jobs")
ALLOWED_SCRIPTS = {
    "validate_raw.py",
    "transform_spark.py",
    "validate_staging.py",
    "publish_warehouse.py",
}


def _extract_lote(**context):
    """Extrae un lote y comparte su identificador con los demás tasks (XCom)."""
    # Importar los jobs durante la ejecución, no durante el parseo del DAG.
    if str(JOBS_DIR) not in sys.path:
        sys.path.insert(0, str(JOBS_DIR))

    from common import get_control_file_path, get_zone_path, load_etl_config, read_json
    from extract_oltp import extract_batch
    from validate_raw import validate_raw_batch

    conf = dict((context["dag_run"].conf or {}))
    cfg = load_etl_config()
    checkpoint = read_json(get_control_file_path(cfg, "extract_checkpoint"), default=None)
    requested_mode = conf.get("mode")
    mode = requested_mode or ("incremental" if checkpoint else "initial")

    if mode not in {"initial", "incremental", "reprocess"}:
        raise ValueError(f"Modo inválido: {mode!r}")

    start_date = conf.get("start_date")
    end_date = conf.get("end_date")
    if mode == "reprocess":
        if not start_date or not end_date:
            raise ValueError("reprocess requiere start_date y end_date ISO-8601.")
        start = datetime.fromisoformat(start_date.replace("Z", "+00:00"))
        end = datetime.fromisoformat(end_date.replace("Z", "+00:00"))
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise ValueError("La ventana debe tener zona horaria y start_date < end_date.")

    lag = conf.get("safety_lag_seconds")
    if lag is not None:
        if isinstance(lag, bool) or not isinstance(lag, int) or lag < 0:
            raise ValueError("safety_lag_seconds debe ser entero no negativo.")

    # Determinístico por ejecución de Airflow: en un retry no creamos otro lote.
    run_id = context["dag_run"].run_id
    digest = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:16]
    batch_id = f"batch_etl_{digest}"
    final_dir = get_zone_path(cfg, "raw") / batch_id
    manifest = read_json(final_dir / "manifest.json", default=None)
    if manifest:
        if manifest.get("status") != "READY" or manifest.get("batch_id") != batch_id:
            raise RuntimeError(f"Lote incompleto o inconsistente en {final_dir}.")
        validate_raw_batch(batch_id)
        if manifest.get("mode") in {"initial", "incremental"}:
            if not checkpoint or checkpoint.get("last_batch_id") != batch_id:
                raise RuntimeError(
                    "El lote ya existe, pero el checkpoint no apunta a él: "
                    "revisar manualmente el estado antes de reintentar."
                )
        # Un mismo run de Airflow puede reintentar sin duplicar extracciones.
        return batch_id

    if mode == "initial" and checkpoint:
        raise ValueError("Ya existe checkpoint: use incremental o reprocess, no initial.")
    if mode == "incremental" and not checkpoint:
        raise ValueError("Falta carga inicial: ejecute el DAG sin mode o con mode=initial.")

    result = extract_batch(
        mode=mode,
        safety_lag_seconds=lag,
        start_date=start_date,
        end_date=end_date,
        batch_id=batch_id,
    )
    validate_raw_batch(batch_id)
    return result["batch_id"]


def _run_job(script: str, **context):
    """Ejecuta un job existente como proceso separado; conserva el mismo batch_id."""
    if script not in ALLOWED_SCRIPTS:
        raise ValueError(f"Job no autorizado en el DAG: {script}")
    batch_id = context["ti"].xcom_pull(task_ids="extract_lote")
    if not batch_id:
        raise RuntimeError("La extracción no entregó batch_id a Airflow XCom.")

    cmd = [sys.executable, "-u", str(JOBS_DIR / script), "--batch-id", str(batch_id)]

    if script == "publish_warehouse.py":
        if str(JOBS_DIR) not in sys.path:
            sys.path.insert(0, str(JOBS_DIR))
        from common import get_control_file_path, get_zone_path, load_etl_config, read_json

        cfg = load_etl_config()
        load_state = read_json(get_control_file_path(cfg, "load_state"), {"batches": {}})
        registry = read_json(get_control_file_path(cfg, "publish_registry"), {})
        lock = read_json(get_zone_path(cfg, "control") / "publishing.lock", None)

        # Repetir una tarea ya aplicada no debe volver a publicar el mismo lote.
        if load_state.get("batches", {}).get(batch_id, {}).get("status") == "APPLIED":
            if registry.get("batch_id") == batch_id and registry.get("status") == "COMPLETED" and not lock:
                return batch_id
            raise RuntimeError("Lote APPLIED con estado de publicación inconsistente; requiere revisión.")

        if lock:
            if lock.get("batch_id") != batch_id:
                raise RuntimeError(
                    "Existe una publicación de otro lote pendiente de recuperación: "
                    f"{lock.get('batch_id')}. No se sobrescribirá."
                )
            # Reintento después de fallo parcial de este mismo lote.
            cmd.append("--recover")

    subprocess.run(cmd, check=True)
    return batch_id

def _register_hive_catalog():
    script = JOBS_DIR / "register_hive_catalog.py"

    subprocess.run(
        [sys.executable, "-u", str(script)],
        check=True,
    )

with DAG(
    dag_id="medicitas_etapa2_olap",
    description="ETL incremental, validado y recuperable de MediCitas",
    start_date=datetime(2026, 12, 1, tzinfo=timezone.utc),
    schedule_interval="@daily",
    catchup=False,
    is_paused_upon_creation=True,  # Activar manualmente tras verificar el entorno
    max_active_runs=1,
    max_active_tasks=1,
    default_args={
        "owner": "medicitas-etapa2",
        "retries": 1,
        "retry_delay": timedelta(minutes=2),
        "execution_timeout": timedelta(hours=2),
    },
    tags=["medicitas", "olap", "etl"],
) as dag:
    extraer = PythonOperator(task_id="extract_lote", python_callable=_extract_lote)
    validar_raw = PythonOperator(
        task_id="validate_raw",
        python_callable=_run_job,
        op_kwargs={"script": "validate_raw.py"},
    )
    transformar = PythonOperator(
        task_id="transform_spark",
        python_callable=_run_job,
        op_kwargs={"script": "transform_spark.py"},
    )
    validar_staging = PythonOperator(
        task_id="validate_staging",
        python_callable=_run_job,
        op_kwargs={"script": "validate_staging.py"},
    )
    publicar = PythonOperator(
        task_id="publish_warehouse",
        python_callable=_run_job,
        op_kwargs={"script": "publish_warehouse.py"},
    )
    registrar_hive = PythonOperator(
        task_id="register_hive_catalog",
        python_callable=_register_hive_catalog,
    )
    extraer >> validar_raw >> transformar >> validar_staging >> publicar >> registrar_hive
