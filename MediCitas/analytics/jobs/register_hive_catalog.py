
"""Registra en Hive Metastore el Data Warehouse Parquet ya existente."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from common import get_logger, get_zone_path, load_etl_config
from hive_catalog import sync_warehouse_catalog

logger = get_logger("register_hive_catalog")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Registra las tablas Parquet del warehouse en Hive Metastore."
    )
    parser.add_argument(
        "--warehouse",
        type=Path,
        help="Ruta alternativa del warehouse (opcional; por defecto usa etl_config.json).",
    )
    args = parser.parse_args()

    cfg = load_etl_config()
    warehouse_dir = args.warehouse or get_zone_path(cfg, "warehouse")

    if not warehouse_dir.is_dir():
        raise FileNotFoundError(f"No existe el warehouse: {warehouse_dir}")

    logger.info("Registrando tablas desde %s", warehouse_dir)
    sync_warehouse_catalog(warehouse_dir)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        get_logger("register_hive_catalog").exception(
            "Falló el registro de Hive Metastore: %s", exc
        )
        sys.exit(1)
