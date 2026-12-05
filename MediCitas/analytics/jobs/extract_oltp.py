"""Módulo 1: Extracción por lotes del OLTP con marca de agua compuesta y manifiestos recuperables.

Requisitos cubiertos:
  - E2-1: Datos de origen sin PII (esquema olap_extract, versión monotónica, vínculo de reprogramación).
  - E2-2: Selección incremental con watermark compuesto (updated_at, appointment_id) y límite superior seguro.
  - E2-3: Lotes recuperables en raw/ con escritura temporal (._tmp) + manifest.json + renombrado atómico.
  - E2-4: Soporte explícito para carga inicial, incremental y reprocesamiento de ventana sin editar código.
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

import psycopg2
from psycopg2.extras import RealDictCursor

from common import (
    atomic_write_json,
    generate_batch_id,
    get_control_file_path,
    get_logger,
    get_oltp_connection_params,
    get_zone_path,
    load_etl_config,
    read_json,
    serialize_value,
)

logger = get_logger("extract_oltp")


def cleanup_orphan_tmp_batches(raw_dir: Path) -> list[str]:
    """Elimina carpetas ._tmp huérfanas de extracciones interrumpidas previamente."""
    cleaned: list[str] = []
    for entry in raw_dir.iterdir():
        if entry.is_dir() and entry.name.endswith("._tmp"):
            logger.warning("Limpiando lote incompleto huérfano: %s", entry.name)
            shutil.rmtree(entry, ignore_errors=True)
            cleaned.append(entry.name)
    return cleaned


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> int:
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            serialized = {k: serialize_value(v) for k, v in row.items()}
            fh.write(json.dumps(serialized, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    return len(rows)


def extract_batch(
    mode: str = "incremental",
    safety_lag_seconds: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    batch_id: str | None = None,
    simulate_crash_mid_write: bool = False,
) -> dict[str, Any]:
    cfg = load_etl_config()
    raw_dir = get_zone_path(cfg, "raw")
    checkpoint_path = get_control_file_path(cfg, "extract_checkpoint")
    load_state_path = get_control_file_path(cfg, "load_state")

    if mode not in {"initial", "incremental", "reprocess"}:
        raise ValueError(f"Modo de extracción inválido: {mode}. Use initial, incremental o reprocess.")

    if mode == "reprocess" and (not start_date or not end_date):
        raise ValueError("El modo 'reprocess' requiere --start-date y --end-date (ISO-8601).")

    # Limpiar restos de corridas interrumpidas antes de empezar
    cleanup_orphan_tmp_batches(raw_dir)

    lag = (
        safety_lag_seconds
        if safety_lag_seconds is not None
        else int(cfg["extraction"]["safety_lag_seconds"])
    )

    checkpoint = read_json(checkpoint_path, default=None)
    lower_updated_at: str | None = None
    lower_appointment_id: int = 0

    if mode == "incremental":
        if not checkpoint:
            raise RuntimeError(
                "No existe extract_checkpoint.json. Ejecute primero una carga '--mode initial'."
            )
        lower_updated_at = checkpoint["last_updated_at"]
        lower_appointment_id = int(checkpoint["last_appointment_id"])
    elif mode == "reprocess":
        lower_updated_at = start_date
        lower_appointment_id = 0

    final_batch_id = batch_id or generate_batch_id(mode)
    tmp_batch_dir = raw_dir / f"{final_batch_id}._tmp"
    final_batch_dir = raw_dir / final_batch_id

    if final_batch_dir.exists():
        raise FileExistsError(f"El lote {final_batch_id} ya existe en {final_batch_dir}.")

    olap_schema = cfg["extraction"]["olap_schema"]
    entities_cfg = cfg["extraction"]["entities"]
    conn_params = get_oltp_connection_params()

    logger.info(
        "Iniciando extracción OLTP | mode=%s | batch_id=%s | safety_lag=%ss | lower=(%s, %s)",
        mode,
        final_batch_id,
        lag,
        lower_updated_at,
        lower_appointment_id,
    )

    # Extracción dentro de una transacción REPEATABLE READ READ ONLY para corte consistente
    conn = psycopg2.connect(**conn_params)
    try:
        conn.set_session(isolation_level="REPEATABLE READ", readonly=True, autocommit=False)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if mode == "reprocess":
                upper_bound_ts = end_date
            else:
                cur.execute(
                    "SELECT (NOW() - make_interval(secs => %s)) AS upper_bound",
                    (lag,),
                )
                upper_bound_ts = cur.fetchone()["upper_bound"]

            # 1. Citas (hechos)
            cur.execute(
                f"SELECT * FROM {olap_schema}.extraer_citas(%s::timestamptz, %s::int, %s::timestamptz)",
                (lower_updated_at, lower_appointment_id, upper_bound_ts),
            )
            appointments_rows = [dict(r) for r in cur.fetchall()]

            # 2. Dimensiones (tamaño reducido: snapshot completo consistente con la misma transacción)
            cur.execute(f"SELECT * FROM {olap_schema}.extraer_clinicas()")
            clinics_rows = [dict(r) for r in cur.fetchall()]

            cur.execute(f"SELECT * FROM {olap_schema}.extraer_profesionales()")
            professionals_rows = [dict(r) for r in cur.fetchall()]

            cur.execute(f"SELECT * FROM {olap_schema}.extraer_servicios()")
            services_rows = [dict(r) for r in cur.fetchall()]

        conn.commit()
    finally:
        conn.close()

    # Escritura en zona temporal ._tmp (nunca es considerado lote listo hasta renombrar)
    tmp_batch_dir.mkdir(parents=True, exist_ok=False)
    try:
        row_counts: dict[str, int] = {}
        row_counts["appointments"] = write_jsonl(
            tmp_batch_dir / entities_cfg["appointments"]["file"],
            appointments_rows,
        )

        if simulate_crash_mid_write:
            logger.error(
                "CA4: Simulando interrupción abrupta a mitad de escritura en %s", tmp_batch_dir
            )
            raise RuntimeError("Interrupción simulada durante la escritura del lote crudo (CA4).")

        row_counts["clinics"] = write_jsonl(
            tmp_batch_dir / entities_cfg["clinics"]["file"],
            clinics_rows,
        )
        row_counts["professionals"] = write_jsonl(
            tmp_batch_dir / entities_cfg["professionals"]["file"],
            professionals_rows,
        )
        row_counts["services"] = write_jsonl(
            tmp_batch_dir / entities_cfg["services"]["file"],
            services_rows,
        )

        # Calcular watermark máximo efectivamente extraído
        if appointments_rows:
            last_row = appointments_rows[-1]
            max_updated_at = serialize_value(last_row["updated_at"])
            max_appointment_id = int(last_row["appointment_id"])
        else:
            max_updated_at = lower_updated_at or serialize_value(upper_bound_ts)
            max_appointment_id = lower_appointment_id

        manifest = {
            "batch_id": final_batch_id,
            "mode": mode,
            "status": "READY",
            "schema_version": cfg["schema_version"],
            "extracted_at": datetime.now(timezone.utc).isoformat(),
            "window": {
                "lower_updated_at": serialize_value(lower_updated_at),
                "lower_appointment_id": lower_appointment_id,
                "upper_bound": serialize_value(upper_bound_ts),
                "max_updated_at": max_updated_at,
                "max_appointment_id": max_appointment_id,
                "safety_lag_seconds": lag,
            },
            "row_counts": row_counts,
            "files": {name: spec["file"] for name, spec in entities_cfg.items()},
            "schemas": {name: spec["columns"] for name, spec in entities_cfg.items()},
        }

        atomic_write_json(tmp_batch_dir / "manifest.json", manifest)

        # Commit atómico del directorio del lote (._tmp -> destino final)
        os.replace(tmp_batch_dir, final_batch_dir)
    except Exception:
        # En fallo simulado dejamos ._tmp intencionalmente para evidenciar CA4;
        # en fallo inesperado también queda marcado como ._tmp (nunca READY)
        raise

    # E2-2/E2-3: no avanzar el checkpoint hasta verificar los archivos persistidos.
    # La validación se ejecuta aquí y nuevamente en el DAG, como doble comprobación.
    from validate_raw import validate_raw_batch
    validate_raw_batch(final_batch_id)

    # Registrar lote como EXTRACTED (separado de su aplicación al warehouse)
    load_state = read_json(load_state_path, default={"batches": {}})
    load_state["batches"][final_batch_id] = {
        "batch_id": final_batch_id,
        "mode": mode,
        "status": "EXTRACTED",
        "extracted_at": manifest["extracted_at"],
        "appointments_count": row_counts["appointments"],
        "raw_path": str(final_batch_dir),
    }
    atomic_write_json(load_state_path, load_state)

    # Solo DESPUÉS de persistir y VALIDAR el lote, avanzar el punto de control.
    if mode in {"initial", "incremental"}:
        new_checkpoint = {
            "last_batch_id": final_batch_id,
            "last_mode": mode,
            "last_updated_at": manifest["window"]["max_updated_at"],
            "last_appointment_id": manifest["window"]["max_appointment_id"],
            "upper_bound": manifest["window"]["upper_bound"],
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        atomic_write_json(checkpoint_path, new_checkpoint)

    logger.info(
        "Lote %s persistido y validado | citas=%d | clinicas=%d | profesionales=%d | servicios=%d",
        final_batch_id,
        row_counts["appointments"],
        row_counts["clinics"],
        row_counts["professionals"],
        row_counts["services"],
    )
    return manifest


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extractor por lotes OLTP -> Zona Cruda (raw/)")
    parser.add_argument("--mode", choices=["initial", "incremental", "reprocess"], default="incremental")
    parser.add_argument("--safety-lag", type=int, default=None, help="Segundos de margen para transacciones en vuelo")
    parser.add_argument("--start-date", type=str, default=None, help="Inicio ISO-8601 (solo modo reprocess)")
    parser.add_argument("--end-date", type=str, default=None, help="Fin ISO-8601 (solo modo reprocess)")
    parser.add_argument("--batch-id", type=str, default=None, help="Identificador explícito de lote (opcional)")
    parser.add_argument(
        "--simulate-crash-mid-write",
        action="store_true",
        help="Simula caída durante la escritura del lote (prueba CA4)",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    try:
        result = extract_batch(
            mode=args.mode,
            safety_lag_seconds=args.safety_lag,
            start_date=args.start_date,
            end_date=args.end_date,
            batch_id=args.batch_id,
            simulate_crash_mid_write=args.simulate_crash_mid_write,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        logger.error("Error en extracción OLTP: %s", exc)
        sys.exit(1)
