"""Pruebas sin base de datos para validación de lotes crudos (Andrés)."""

import json
import sys
from pathlib import Path

import pytest

JOBS_DIR = Path(__file__).resolve().parents[1] / "jobs"
sys.path.insert(0, str(JOBS_DIR))
import validate_raw  # noqa: E402


@pytest.fixture
def batch_fixture(tmp_path, monkeypatch):
    cfg = {
        "datalake_path": str(tmp_path),
        "zones": {"raw": "raw"},
        "extraction": {"entities": {"appointments": {}, "clinics": {}}},
    }
    monkeypatch.setattr(validate_raw, "load_etl_config", lambda: cfg)
    bid = "batch_prueba_1"
    directory = tmp_path / "raw" / bid
    directory.mkdir(parents=True)
    files = {"appointments": "appointments.jsonl", "clinics": "clinics.jsonl"}
    appts = [{"clinic_id": 1, "appointment_id": 9}, {"clinic_id": 1, "appointment_id": 10}]
    (directory / "appointments.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in appts), encoding="utf-8"
    )
    (directory / "clinics.jsonl").write_text(json.dumps({"clinic_id": 1}) + "\n", encoding="utf-8")
    manifest = {
        "batch_id": bid,
        "status": "READY",
        "mode": "initial",
        "files": files,
        "row_counts": {"appointments": 2, "clinics": 1},
        "schemas": {"appointments": ["clinic_id", "appointment_id"], "clinics": ["clinic_id"]},
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory, bid, manifest


def test_lote_valido(batch_fixture):
    _, bid, _ = batch_fixture
    result = validate_raw.validate_raw_batch(bid)
    assert result["status"] == "VALID"
    assert result["verified_counts"] == {"appointments": 2, "clinics": 1}


def test_detecta_segunda_fila_sin_columna(batch_fixture):
    directory, bid, _ = batch_fixture
    (directory / "appointments.jsonl").write_text(
        '{"clinic_id": 1, "appointment_id": 9}\n{"clinic_id": 1}\n', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="línea 2"):
        validate_raw.validate_raw_batch(bid)


def test_detecta_entidad_omitida_en_manifiesto(batch_fixture):
    directory, bid, manifest = batch_fixture
    manifest["files"].pop("clinics")
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="Entidades del manifiesto incompletas"):
        validate_raw.validate_raw_batch(bid)


def test_rechaza_lote_incompleto(batch_fixture):
    directory, bid, manifest = batch_fixture
    manifest["status"] = "WRITING"
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="no está en estado READY"):
        validate_raw.validate_raw_batch(bid)


def test_rechaza_conteo_incorrecto(batch_fixture):
    directory, bid, manifest = batch_fixture
    manifest["row_counts"]["appointments"] = 3
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="Conteo inconsistente"):
        validate_raw.validate_raw_batch(bid)
