"""Pruebas unitarias de common.py y configuración automática etl_config.json."""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

import common


def test_load_etl_config_contiene_zonas_esperadas():
    cfg = common.load_etl_config()
    assert cfg["schema_version"] == "1.0.0"
    assert set(cfg["zones"].keys()) == {"raw", "staging", "quarantine", "warehouse", "control"}


def test_load_etl_config_contiene_entidades_sin_pii():
    cfg = common.load_etl_config()
    entities = cfg["extraction"]["entities"]
    assert set(entities.keys()) == {"appointments", "clinics", "professionals", "services"}
    for spec in entities.values():
        cols = set(spec["columns"])
        assert "identification" not in cols
        assert "email" not in cols
        assert "phone" not in cols
        assert "content" not in cols


def test_load_etl_config_respeta_variable_datalake_path(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    cfg = common.load_etl_config()
    assert cfg["datalake_path"] == str(tmp_path)


def test_get_zone_path_crea_directorio(monkeypatch, tmp_path):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    cfg = common.load_etl_config()
    raw_path = common.get_zone_path(cfg, "raw")
    assert raw_path.is_dir()
    assert raw_path == tmp_path / "raw"


@pytest.mark.parametrize("zone", ["raw", "staging", "quarantine", "warehouse", "control"])
def test_get_zone_path_todas_las_zonas(monkeypatch, tmp_path, zone):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    cfg = common.load_etl_config()
    p = common.get_zone_path(cfg, zone)
    assert p.is_dir()
    assert p.name == zone


@pytest.mark.parametrize("key", ["extract_checkpoint", "load_state", "publish_registry"])
def test_get_control_file_path_valido(monkeypatch, tmp_path, key):
    monkeypatch.setenv("DATALAKE_PATH", str(tmp_path))
    cfg = common.load_etl_config()
    p = common.get_control_file_path(cfg, key)
    assert p.parent == tmp_path / "control"
    assert p.suffix == ".json"


def test_atomic_write_json_escribe_y_no_deja_tmp(tmp_path):
    target = tmp_path / "sub" / "estado.json"
    payload = {"ok": True, "count": 42}
    common.atomic_write_json(target, payload)
    assert target.is_file()
    assert common.read_json(target) == payload
    tmp_leftovers = list(target.parent.glob("*.tmp"))
    assert tmp_leftovers == []


def test_read_json_retorna_default_si_no_existe(tmp_path):
    assert common.read_json(tmp_path / "inexistente.json", default={"vacio": True}) == {"vacio": True}


def test_serialize_value_datetime_con_zona_convierte_a_utc():
    cr_tz = timezone(timedelta(hours=-6))
    dt = datetime(2026, 12, 1, 8, 0, 0, tzinfo=cr_tz)
    assert common.serialize_value(dt) == "2026-12-01T14:00:00+00:00"


def test_serialize_value_datetime_naive_asume_utc():
    dt = datetime(2026, 12, 1, 14, 0, 0)
    assert common.serialize_value(dt) == "2026-12-01T14:00:00+00:00"


def test_serialize_value_date_iso():
    assert common.serialize_value(date(2026, 12, 9)) == "2026-12-09"


def test_serialize_value_primitivos_sin_cambio():
    assert common.serialize_value(123) == 123
    assert common.serialize_value("hola") == "hola"
    assert common.serialize_value(None) is None


@pytest.mark.parametrize("mode", ["initial", "incremental", "reprocess"])
def test_generate_batch_id_formato_y_unicidad(mode):
    b1 = common.generate_batch_id(mode)
    b2 = common.generate_batch_id(mode)
    assert b1.startswith(f"batch_{mode}_")
    assert b1 != b2


def test_get_oltp_connection_params_usa_env(monkeypatch):
    monkeypatch.setenv("OLTP_HOST", "pg-test")
    monkeypatch.setenv("OLTP_PORT", "5439")
    monkeypatch.setenv("OLTP_DB", "db-test")
    monkeypatch.setenv("ETL_READER_USER", "reader-test")
    monkeypatch.setenv("ETL_READER_PASSWORD", "secret-test")
    params = common.get_oltp_connection_params()
    assert params == {
        "host": "pg-test",
        "port": 5439,
        "dbname": "db-test",
        "user": "reader-test",
        "password": "secret-test",
    }
