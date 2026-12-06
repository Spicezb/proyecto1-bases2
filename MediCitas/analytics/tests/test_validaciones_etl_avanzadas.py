"""Pruebas avanzadas de validación cruda, validación de staging y publicación recuperable."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from common import atomic_write_json, read_json
import hive_catalog
from publish_warehouse import publish_batch, rollback_publication
from validate_raw import validate_raw_batch
from validate_staging import validate_staging_batch


@pytest.fixture(autouse=True)
def _mock_hive_sync(monkeypatch):
    monkeypatch.setattr(hive_catalog, "sync_warehouse_catalog", lambda *_a, **_kw: None)


def _crear_lote_raw_valido(raw_dir: Path, batch_id: str) -> Path:
    bdir = raw_dir / batch_id
    bdir.mkdir(parents=True, exist_ok=True)
    files = {
        "appointments": ("appointments.jsonl", [{"clinic_id": 1, "appointment_id": 1}]),
        "clinics": ("clinics.jsonl", [{"clinic_id": 1, "clinic_name": "c1"}]),
        "professionals": ("professionals.jsonl", [{"clinic_id": 1, "clinic_professional_id": 1}]),
        "services": ("services.jsonl", [{"clinic_id": 1, "clinic_service_id": 1}]),
    }
    for _, (fname, rows) in files.items():
        with (bdir / fname).open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    atomic_write_json(
        bdir / "manifest.json",
        {
            "batch_id": batch_id,
            "mode": "incremental",
            "status": "READY",
            "files": {k: v[0] for k, v in files.items()},
            "row_counts": {k: len(v[1]) for k, v in files.items()},
            "schemas": {k: list(v[1][0].keys()) for k, v in files.items()},
            "window": {},
        },
    )
    return bdir


# --- VALIDATE RAW ---
def test_validate_raw_aprueba_lote_integro(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    _crear_lote_raw_valido(tmp_path / "raw", "batch_ok_1")
    res = validate_raw_batch("batch_ok_1")
    assert res["status"] == "VALID"
    assert res["verified_counts"]["appointments"] == 1


def test_validate_raw_rechaza_directorio_tmp(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    _crear_lote_raw_valido(tmp_path / "raw", "batch_tmp._tmp")
    with pytest.raises(ValueError, match="inexistente o incompleto"):
        validate_raw_batch("batch_tmp._tmp")


def test_validate_raw_rechaza_lote_inexistente(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    with pytest.raises(ValueError, match="inexistente"):
        validate_raw_batch("batch_no_existe")


def test_validate_raw_rechaza_sin_manifest(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    bdir = _crear_lote_raw_valido(tmp_path / "raw", "batch_no_manifest")
    (bdir / "manifest.json").unlink()
    with pytest.raises(ValueError, match="Falta manifest.json"):
        validate_raw_batch("batch_no_manifest")


def test_validate_raw_rechaza_status_no_ready(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    bdir = _crear_lote_raw_valido(tmp_path / "raw", "batch_in_progress")
    m = read_json(bdir / "manifest.json")
    m["status"] = "IN_PROGRESS"
    atomic_write_json(bdir / "manifest.json", m)
    with pytest.raises(ValueError, match="no está en estado READY"):
        validate_raw_batch("batch_in_progress")


def test_validate_raw_rechaza_batch_id_inconsistente(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    bdir = _crear_lote_raw_valido(tmp_path / "raw", "batch_mismatch")
    m = read_json(bdir / "manifest.json")
    m["batch_id"] = "otro_id"
    atomic_write_json(bdir / "manifest.json", m)
    with pytest.raises(ValueError, match="Inconsistencia de batch_id"):
        validate_raw_batch("batch_mismatch")


def test_validate_raw_rechaza_archivo_faltante(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    bdir = _crear_lote_raw_valido(tmp_path / "raw", "batch_missing_file")
    (bdir / "services.jsonl").unlink()
    with pytest.raises(ValueError, match="Archivo faltante"):
        validate_raw_batch("batch_missing_file")


def test_validate_raw_rechaza_conteo_inconsistente(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    bdir = _crear_lote_raw_valido(tmp_path / "raw", "batch_bad_count")
    m = read_json(bdir / "manifest.json")
    m["row_counts"]["appointments"] = 99
    atomic_write_json(bdir / "manifest.json", m)
    with pytest.raises(ValueError, match="Conteo inconsistente"):
        validate_raw_batch("batch_bad_count")


def test_validate_raw_rechaza_columna_faltante_en_esquema(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    bdir = _crear_lote_raw_valido(tmp_path / "raw", "batch_bad_schema")
    m = read_json(bdir / "manifest.json")
    m["schemas"]["appointments"].append("columna_obligatoria_extra")
    atomic_write_json(bdir / "manifest.json", m)
    with pytest.raises(ValueError, match="Esquema inválido"):
        validate_raw_batch("batch_bad_schema")


# --- VALIDATE STAGING ---
def test_validate_staging_rechaza_sin_manifest(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        validate_staging_batch("batch_inexistente")


def test_validate_staging_rechaza_estado_invalido(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    sdir = tmp_path / "staging" / "batch_bad_state"
    sdir.mkdir(parents=True)
    atomic_write_json(sdir / "staging_manifest.json", {"batch_id": "batch_bad_state", "status": "FAILED"})
    with pytest.raises(ValueError, match="Estado inválido"):
        validate_staging_batch("batch_bad_state")


# --- PUBLISH WAREHOUSE (LOCK, ROLLBACK Y PRESERVACIÓN DE PARTICIONES AJENAS) ---
def _crear_staging_listo(tmp_path: Path, batch_id: str, partitions: list[str], tag: str = "v1") -> None:
    sdir = tmp_path / "staging" / batch_id
    for dim in ("dim_clinica", "dim_servicio", "dim_profesional", "dim_fecha"):
        ddir = sdir / dim
        ddir.mkdir(parents=True, exist_ok=True)
        (ddir / "part-0.parquet").write_text(f"{dim}-{tag}", encoding="utf-8")
    for p in partitions:
        pdir = sdir / "fact_citas" / f"anio_mes={p}"
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "part-0.parquet").write_text(f"fact-{p}-{tag}", encoding="utf-8")
    atomic_write_json(
        sdir / "staging_manifest.json",
        {
            "batch_id": batch_id,
            "status": "VALIDATED",
            "validation_status": "PASSED",
            "affected_partitions": partitions,
            "metrics": {"staged_fact_rows": len(partitions)},
        },
    )


def test_publish_rechaza_lote_no_validado(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    sdir = tmp_path / "staging" / "batch_unvalidated"
    sdir.mkdir(parents=True)
    atomic_write_json(sdir / "staging_manifest.json", {"batch_id": "batch_unvalidated", "validation_status": "FAILED"})
    with pytest.raises(RuntimeError, match="no ha pasado validate_staging"):
        publish_batch("batch_unvalidated")


def test_publish_conserva_particiones_ajenas_al_lote(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    _crear_staging_listo(tmp_path, "b1", ["2026-10", "2026-11"], tag="v1")
    publish_batch("b1")

    _crear_staging_listo(tmp_path, "b2", ["2026-11"], tag="v2")
    publish_batch("b2")

    assert (tmp_path / "warehouse" / "fact_citas" / "anio_mes=2026-10" / "part-0.parquet").read_text() == "fact-2026-10-v1"
    assert (tmp_path / "warehouse" / "fact_citas" / "anio_mes=2026-11" / "part-0.parquet").read_text() == "fact-2026-11-v2"


def test_publish_lock_activo_bloquea_otro_lote(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    _crear_staging_listo(tmp_path, "b_crash", ["2026-10", "2026-11"], tag="v1")
    _crear_staging_listo(tmp_path, "b_otro", ["2026-12"], tag="v1")

    with pytest.raises(RuntimeError, match="Interrupción simulada"):
        publish_batch("b_crash", simulate_crash_mid_publish=True)

    assert (tmp_path / "control" / "publishing.lock").is_file()
    with pytest.raises(RuntimeError, match="publishing.lock"):
        publish_batch("b_otro")


def test_publish_rollback_restaura_version_previa_y_libera_lock(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    _crear_staging_listo(tmp_path, "b_base", ["2026-10", "2026-11"], tag="v1")
    publish_batch("b_base")

    _crear_staging_listo(tmp_path, "b_fail", ["2026-10", "2026-11"], tag="v2")
    with pytest.raises(RuntimeError, match="Interrupción simulada"):
        publish_batch("b_fail", simulate_crash_mid_publish=True)

    assert (tmp_path / "warehouse" / "fact_citas" / "anio_mes=2026-10" / "part-0.parquet").read_text() == "fact-2026-10-v2"
    res = rollback_publication("b_fail")
    assert res["status"] == "ROLLED_BACK"
    assert not (tmp_path / "control" / "publishing.lock").exists()
    assert (tmp_path / "warehouse" / "fact_citas" / "anio_mes=2026-10" / "part-0.parquet").read_text() == "fact-2026-10-v1"
    assert (tmp_path / "warehouse" / "fact_citas" / "anio_mes=2026-11" / "part-0.parquet").read_text() == "fact-2026-11-v1"


def test_publish_resume_completa_particiones_y_marca_applied(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    _crear_staging_listo(tmp_path, "b_res", ["2026-10", "2026-11", "2026-12"], tag="v1")

    with pytest.raises(RuntimeError, match="Interrupción simulada"):
        publish_batch("b_res", simulate_crash_mid_publish=True)

    res = publish_batch("b_res", recover=True)
    assert res["status"] == "COMPLETED"
    assert all(st == "COMMITTED" for st in res["partitions"].values())
    assert not (tmp_path / "control" / "publishing.lock").exists()
    load_state = read_json(tmp_path / "control" / "load_state.json")
    assert load_state["batches"]["b_res"]["status"] == "APPLIED"


def test_publish_lote_vacio_sin_particiones_actualiza_dimensiones(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    _crear_staging_listo(tmp_path, "b_empty", [], tag="dims-only")
    res = publish_batch("b_empty")
    assert res["status"] == "COMPLETED"
    assert res["partitions"] == {}
    assert (tmp_path / "warehouse" / "dim_profesional" / "part-0.parquet").read_text() == "dim_profesional-dims-only"


def test_rollback_sin_registro_lanza_error(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    with pytest.raises(RuntimeError, match="No existe registro"):
        rollback_publication("batch_no_registrado")
