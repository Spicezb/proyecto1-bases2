"""Módulo 3: Publicador recuperable por particiones (staging/ -> warehouse/).

Requisitos cubiertos:
  - E2-8: Zona de preparación separada, validación previa, registro de particiones
          pendientes/completadas y bloqueo de consultas analíticas (publishing.lock)
          durante la publicación y recuperación.
  - CA4:  Interrupción a mitad de publicación mantiene el lock activo sin exponer
          resultados parciales; soporta recuperación (resume) y reversión (rollback)
          conservando intactas las particiones ajenas al lote.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import sys
import tempfile
from functools import wraps
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from common import (
    atomic_write_json,
    get_control_file_path,
    get_logger,
    get_zone_path,
    load_etl_config,
    read_json,
)

logger = get_logger("publish_warehouse")

DIMENSIONS = ["dim_clinica", "dim_servicio", "dim_profesional", "dim_fecha"]


def _replace_directory_safely(src_dir: Path, dst_dir: Path, backup_dir: Path) -> None:
    """Respalda dst_dir (si existe) y sustituye dst_dir con copia limpia de src_dir."""
    dst_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp_target = dst_dir.parent / f".{dst_dir.name}._incoming"
    if tmp_target.exists():
        shutil.rmtree(tmp_target)

    shutil.copytree(src_dir, tmp_target)

    # Respaldar versión anterior solo una vez por lote para permitir rollback seguro
    if dst_dir.exists() and not backup_dir.exists():
        backup_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(dst_dir, backup_dir)

    if dst_dir.exists():
        old_swap = dst_dir.parent / f".{dst_dir.name}._old"
        if old_swap.exists():
            shutil.rmtree(old_swap)
        os.replace(dst_dir, old_swap)
        os.replace(tmp_target, dst_dir)
        shutil.rmtree(old_swap, ignore_errors=True)
    else:
        os.replace(tmp_target, dst_dir)


def _serialized_publication(function):
    """Serializa publicaciones y recuperaciones en el mismo volumen.

    El archivo publishing.mutex es permanente. El lock del sistema operativo
    (flock) se libera al cerrar el descriptor, incluso si el proceso termina
    abruptamente. publishing.lock, en cambio, sigue siendo la marca persistente
    de una publicación pendiente de recuperación.
    """
    @wraps(function)
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        cfg = load_etl_config()
        mutex_path = get_zone_path(cfg, "control") / "publishing.mutex"
        with mutex_path.open("a+b") as mutex_file:
            try:
                fcntl.flock(mutex_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(
                    "Existe otro proceso publicando o recuperando el warehouse "
                    "(publishing.mutex ocupado)."
                ) from exc
            try:
                return function(*args, **kwargs)
            finally:
                fcntl.flock(mutex_file.fileno(), fcntl.LOCK_UN)

    return wrapper


def _acquire_lock(lock_path: Path, batch_id: str, allow_same_batch: bool = False) -> None:
    """Crea publishing.lock de forma exclusiva y con JSON completo.

    Un archivo temporal se escribe y sincroniza primero. os.link realiza
    después la creación exclusiva de publishing.lock: a diferencia de
    os.replace, nunca reemplaza un lock adquirido por otro proceso.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "batch_id": batch_id,
        "status": "PUBLISHING",
        "queries_blocked": True,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{lock_path.name}.", suffix=".tmp", dir=str(lock_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(payload, output, ensure_ascii=False, indent=2)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(temp_name, lock_path)
        except FileExistsError as exc:
            existing = read_json(lock_path, default=None)
            if allow_same_batch and existing and existing.get("batch_id") == batch_id:
                return
            owner = existing.get("batch_id") if isinstance(existing, dict) else "desconocido"
            raise RuntimeError(
                f"Existe una publicación/recuperación activa (publishing.lock) para lote '{owner}'. "
                "Resuelva la recuperación (--recover --action resume|rollback) antes de iniciar otro lote."
            ) from exc
    finally:
        Path(temp_name).unlink(missing_ok=True)


def _release_lock(lock_path: Path) -> None:
    if lock_path.exists():
        lock_path.unlink()


@_serialized_publication
def rollback_publication(batch_id: str) -> dict[str, Any]:
    """Revierte una publicación interrumpida restaurando las particiones respaldadas."""
    cfg = load_etl_config()
    control_dir = get_zone_path(cfg, "control")
    warehouse_dir = get_zone_path(cfg, "warehouse")
    registry_path = get_control_file_path(cfg, "publish_registry")
    lock_path = control_dir / "publishing.lock"
    backup_root = control_dir / "_publish_backup" / batch_id

    registry = read_json(registry_path, default=None)
    if not registry or registry.get("batch_id") != batch_id:
        raise RuntimeError(f"No existe registro de publicación pendiente para el lote {batch_id}.")

    logger.warning("Iniciando ROLLBACK de publicación para lote %s...", batch_id)

    # Restaurar particiones de fact_citas
    for part, state in registry.get("partitions", {}).items():
        if state == "COMMITTED":
            dst_part = warehouse_dir / "fact_citas" / f"anio_mes={part}"
            bak_part = backup_root / "fact_citas" / f"anio_mes={part}"
            if bak_part.exists():
                if dst_part.exists():
                    shutil.rmtree(dst_part)
                shutil.copytree(bak_part, dst_part)
            elif dst_part.exists():
                shutil.rmtree(dst_part)
            registry["partitions"][part] = "ROLLED_BACK"

    # Restaurar dimensiones
    for dim, state in registry.get("dimensions", {}).items():
        if state == "COMMITTED":
            dst_dim = warehouse_dir / dim
            bak_dim = backup_root / dim
            if bak_dim.exists():
                if dst_dim.exists():
                    shutil.rmtree(dst_dim)
                shutil.copytree(bak_dim, dst_dim)
            elif dst_dim.exists():
                shutil.rmtree(dst_dim)
            registry["dimensions"][dim] = "ROLLED_BACK"

    # Mantener el catálogo Hive alineado con los archivos restaurados
    # (se omite si es un directorio temporal de prueba bajo /tmp/ o si se solicita explícitamente).
    if not (
        os.getenv("MEDICITAS_SKIP_HIVE_SYNC", "").lower() in {"1", "true", "yes"}
        or str(Path(warehouse_dir).resolve()).startswith("/tmp/")
    ):
        from hive_catalog import sync_warehouse_catalog
        sync_warehouse_catalog(warehouse_dir)

    registry["status"] = "ROLLED_BACK"
    registry["finished_at"] = datetime.now(timezone.utc).isoformat()
    atomic_write_json(registry_path, registry)

    if backup_root.exists():
        shutil.rmtree(backup_root, ignore_errors=True)
    _release_lock(lock_path)

    logger.info("ROLLBACK completado para %s. Consultas analíticas rehabilitadas.", batch_id)
    return registry


@_serialized_publication
def publish_batch(
    batch_id: str,
    recover: bool = False,
    simulate_crash_mid_publish: bool = False,
) -> dict[str, Any]:
    cfg = load_etl_config()
    control_dir = get_zone_path(cfg, "control")
    staging_batch_dir = get_zone_path(cfg, "staging") / batch_id
    warehouse_dir = get_zone_path(cfg, "warehouse")
    registry_path = get_control_file_path(cfg, "publish_registry")
    load_state_path = get_control_file_path(cfg, "load_state")
    lock_path = control_dir / "publishing.lock"
    backup_root = control_dir / "_publish_backup" / batch_id

    staging_manifest = read_json(staging_batch_dir / "staging_manifest.json", default=None)
    if not staging_manifest:
        raise FileNotFoundError(f"No existe staging_manifest.json en {staging_batch_dir}")

    if staging_manifest.get("validation_status") != "PASSED":
        raise RuntimeError(
            f"El lote {batch_id} no ha pasado validate_staging.py (estado: {staging_manifest.get('validation_status')})."
        )

    _acquire_lock(lock_path, batch_id, allow_same_batch=recover)

    affected_partitions: list[str] = staging_manifest.get("affected_partitions", [])

    # Inicializar o retomar publish_registry.json
    existing_registry = read_json(registry_path, default=None)
    if recover and existing_registry and existing_registry.get("batch_id") == batch_id:
        registry = existing_registry
        registry["status"] = "RECOVERING"
        logger.info("Retomando publicación interrumpida para lote %s desde publish_registry.json", batch_id)
    else:
        registry = {
            "batch_id": batch_id,
            "status": "PUBLISHING",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "dimensions": {d: "PENDING" for d in DIMENSIONS},
            "partitions": {p: "PENDING" for p in affected_partitions},
        }
        atomic_write_json(registry_path, registry)

    # 1. Publicar dimensiones
    for dim in DIMENSIONS:
        if registry["dimensions"].get(dim) == "COMMITTED":
            continue
        src_dim = staging_batch_dir / dim
        dst_dim = warehouse_dir / dim
        bak_dim = backup_root / dim
        _replace_directory_safely(src_dim, dst_dim, bak_dim)
        registry["dimensions"][dim] = "COMMITTED"
        atomic_write_json(registry_path, registry)

    # 2. Publicar SOLO las particiones afectadas de fact_citas
    committed_this_run = 0
    for part in affected_partitions:
        if registry["partitions"].get(part) == "COMMITTED":
            continue

        src_part = staging_batch_dir / "fact_citas" / f"anio_mes={part}"
        dst_part = warehouse_dir / "fact_citas" / f"anio_mes={part}"
        bak_part = backup_root / "fact_citas" / f"anio_mes={part}"

        if not src_part.is_dir():
            raise FileNotFoundError(f"Partición faltante en staging: {src_part}")

        _replace_directory_safely(src_part, dst_part, bak_part)
        registry["partitions"][part] = "COMMITTED"
        atomic_write_json(registry_path, registry)
        committed_this_run += 1

        if simulate_crash_mid_publish and committed_this_run == 1 and len(affected_partitions) > 1:
            registry["status"] = "FAILED_PARTIAL"
            atomic_write_json(registry_path, registry)
            logger.error(
                "CA4: Interrupción simulada tras publicar partición %s. publishing.lock permanece ACTIVO.",
                part,
            )
            raise RuntimeError(
                f"Interrupción simulada a mitad de publicación (partición {part} publicada, restantes PENDING)."
            )

    # 3. Sincronizar Hive antes de declarar COMPLETED y liberar el bloqueo.
    # Si falla el catálogo, el lock/registro permanecen para permitir recuperación.
    # (Se omite si es un directorio temporal de prueba bajo /tmp/ para no pisar el Metastore real.)
    if not (
        os.getenv("MEDICITAS_SKIP_HIVE_SYNC", "").lower() in {"1", "true", "yes"}
        or str(Path(warehouse_dir).resolve()).startswith("/tmp/")
    ):
        from hive_catalog import sync_warehouse_catalog
        sync_warehouse_catalog(warehouse_dir)

    # 4. Marcar publicación completa, actualizar load_state.json y liberar lock
    registry["status"] = "COMPLETED"
    registry["finished_at"] = datetime.now(timezone.utc).isoformat()
    atomic_write_json(registry_path, registry)

    load_state = read_json(load_state_path, default={"batches": {}})
    batch_entry = load_state["batches"].get(batch_id, {"batch_id": batch_id})
    batch_entry.update(
        {
            "status": "APPLIED",
            "applied_at": registry["finished_at"],
            "affected_partitions": affected_partitions,
            "metrics": staging_manifest.get("metrics", {}),
        }
    )
    load_state["batches"][batch_id] = batch_entry
    load_state["last_applied_batch_id"] = batch_id
    load_state["last_applied_at"] = registry["finished_at"]
    atomic_write_json(load_state_path, load_state)

    if backup_root.exists():
        shutil.rmtree(backup_root, ignore_errors=True)
    _release_lock(lock_path)

    logger.info(
        "Publicación COMPLETED para lote %s | particiones=%s | publishing.lock liberado.",
        batch_id,
        affected_partitions,
    )
    return registry


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Publicador recuperable staging/ -> warehouse/")
    parser.add_argument("--batch-id", required=True, help="Identificador del lote validado en staging/")
    parser.add_argument("--recover", action="store_true", help="Modo recuperación sobre un lote interrumpido")
    parser.add_argument(
        "--action",
        choices=["resume", "rollback"],
        default="resume",
        help="Acción de recuperación: resume (completar) o rollback (revertir)",
    )
    parser.add_argument(
        "--simulate-crash-mid-publish",
        action="store_true",
        help="Simula fallo tras publicar la primera partición (prueba CA4)",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    try:
        if args.recover and args.action == "rollback":
            result = rollback_publication(args.batch_id)
        else:
            result = publish_batch(
                batch_id=args.batch_id,
                recover=args.recover,
                simulate_crash_mid_publish=args.simulate_crash_mid_publish,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        logger.error("Error en publicación para lote %s: %s", args.batch_id, exc)
        sys.exit(1)
