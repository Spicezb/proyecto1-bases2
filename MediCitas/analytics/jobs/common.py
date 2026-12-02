"""Utilidades compartidas para el pipeline ETL de MediCitas."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s - %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    logger.setLevel(os.environ.get("ETL_LOG_LEVEL", "INFO").upper())
    return logger


def load_etl_config() -> dict[str, Any]:
    """Carga automáticamente analytics/config/etl_config.json."""
    env_path = os.environ.get("ETL_CONFIG_PATH")
    candidates = [
        Path(env_path) if env_path else None,
        Path("/opt/airflow/config/etl_config.json"),
        Path(__file__).resolve().parent.parent / "config" / "etl_config.json",
    ]
    for path in candidates:
        if path and path.is_file():
            with path.open("r", encoding="utf-8") as fh:
                cfg = json.load(fh)
            cfg["datalake_path"] = os.environ.get("DATALAKE_PATH", cfg["datalake_path"])
            return cfg
    raise FileNotFoundError("No se encontró el archivo de configuración etl_config.json.")


def get_zone_path(cfg: dict[str, Any], zone: str) -> Path:
    base = Path(cfg["datalake_path"])
    zone_dir = base / cfg["zones"][zone]
    zone_dir.mkdir(parents=True, exist_ok=True)
    return zone_dir


def get_control_file_path(cfg: dict[str, Any], key: str) -> Path:
    return get_zone_path(cfg, "control") / cfg["control_files"][key]


def read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def atomic_write_json(path: Path, payload: Any) -> None:
    """Escribe un archivo JSON de forma atómica usando archivo temporal + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, default=serialize_value)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def serialize_value(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc).isoformat()
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def generate_batch_id(mode: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    short_uid = uuid.uuid4().hex[:6]
    return f"batch_{mode}_{ts}_{short_uid}"


def get_oltp_connection_params() -> dict[str, Any]:
    return {
        "host": os.environ.get("OLTP_HOST", os.environ.get("DB_HOST", "postgres")),
        "port": int(os.environ.get("OLTP_PORT", os.environ.get("DB_PORT", "5432"))),
        "dbname": os.environ.get("OLTP_DB", os.environ.get("DB_NAME", "medicitas")),
        "user": os.environ.get("ETL_READER_USER", "medicitas_etl_reader"),
        "password": os.environ.get("ETL_READER_PASSWORD", "etl_reader123"),
    }
