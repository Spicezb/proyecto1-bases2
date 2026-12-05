"""Validador de lotes crudos (raw/) antes de iniciar transformaciones PySpark.

Verifica que:
  1. El lote exista y NO sea un directorio temporal (._tmp).
  2. Exista manifest.json con status == 'READY'.
  3. Existan todos los archivos .jsonl declarados en el manifiesto.
  4. El conteo real de líneas y las columnas de cada archivo coincidan con el manifiesto.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from common import get_logger, get_zone_path, load_etl_config, read_json

logger = get_logger("validate_raw")


def validate_raw_batch(batch_id: str) -> dict[str, Any]:
    cfg = load_etl_config()
    raw_dir = get_zone_path(cfg, "raw")
    batch_dir = raw_dir / batch_id

    if batch_id.endswith("._tmp") or not batch_dir.is_dir():
        raise ValueError(f"Lote crudo inexistente o incompleto: {batch_id}")

    manifest_path = batch_dir / "manifest.json"
    manifest = read_json(manifest_path, default=None)
    if not manifest:
        raise ValueError(f"Falta manifest.json en el lote {batch_id}.")

    if manifest.get("status") != "READY":
        raise ValueError(f"El lote {batch_id} no está en estado READY (actual: {manifest.get('status')}).")

    if manifest.get("batch_id") != batch_id:
        raise ValueError(f"Inconsistencia de batch_id en manifest.json: {manifest.get('batch_id')} != {batch_id}.")

    expected_files: dict[str, str] = manifest.get("files", {})
    expected_counts: dict[str, int] = manifest.get("row_counts", {})
    expected_schemas: dict[str, list[str]] = manifest.get("schemas", {})
    required_entities = set(cfg["extraction"]["entities"])
    if set(expected_files) != required_entities:
        raise ValueError(
            f"Entidades del manifiesto incompletas: esperadas={sorted(required_entities)}, "
            f"encontradas={sorted(expected_files)}"
        )

    verified_counts: dict[str, int] = {}
    for entity, filename in expected_files.items():
        file_path = batch_dir / filename
        if not file_path.is_file():
            raise ValueError(f"Archivo faltante en lote {batch_id}: {filename}")

        actual_count = 0
        expected_cols = set(expected_schemas.get(entity, []))
        with file_path.open("r", encoding="utf-8") as fh:
            for line_num, line in enumerate(fh, start=1):
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                actual_count += 1
                if not isinstance(record, dict):
                    raise ValueError(f"Registro {line_num} de {filename} no es un objeto JSON.")
                if expected_cols:
                    missing = expected_cols - set(record.keys())
                    if missing:
                        raise ValueError(
                            f"Esquema inválido en {filename}, línea {line_num}: "
                            f"faltan columnas {sorted(missing)}"
                        )

        if actual_count != expected_counts.get(entity):
            raise ValueError(
                f"Conteo inconsistente en {filename}: manifiesto={expected_counts.get(entity)} vs real={actual_count}"
            )
        verified_counts[entity] = actual_count

    summary = {
        "batch_id": batch_id,
        "status": "VALID",
        "mode": manifest.get("mode"),
        "verified_counts": verified_counts,
        "window": manifest.get("window"),
    }
    logger.info("Lote crudo %s validado correctamente: %s", batch_id, verified_counts)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Valida integridad de un lote en raw/")
    parser.add_argument("--batch-id", required=True, help="Identificador del lote a validar")
    args = parser.parse_args()
    try:
        res = validate_raw_batch(args.batch_id)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    except Exception as exc:
        logger.error("Validación fallida para lote %s: %s", args.batch_id, exc)
        sys.exit(1)
