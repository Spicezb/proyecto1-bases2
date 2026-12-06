"""CA6 / E2-9 / SCD2: Conciliación integral del conjunto pequeño de control contra control_expected.json.

Ejecuta el pipeline real (transform_spark -> validate_staging -> publish_warehouse)
en dos lotes secuenciales sobre una ruta temporal aislada (sin tocar el warehouse oficial),
y evalúa las 4 consultas SQL oficiales de analytics/queries/*.sql contra los resultados
esperados calculados manualmente en analytics/datasets/control_expected.json.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pyspark.sql import SparkSession

from common import atomic_write_json
from publish_warehouse import publish_batch
from transform_spark import transform_batch
from validate_staging import validate_staging_batch


def _locate_dir(name: str) -> Path:
    candidates = [
        Path(f"/opt/airflow/{name}"),
        Path(__file__).resolve().parent.parent / name,
    ]
    for p in candidates:
        if p.is_dir():
            return p
    raise FileNotFoundError(f"No se encontró el directorio {name}")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def _build_raw_batch(raw_root: Path, batch_id: str, clinics, services, professionals, appointments) -> None:
    bdir = raw_root / batch_id
    bdir.mkdir(parents=True, exist_ok=True)
    _write_jsonl(bdir / "clinics.jsonl", clinics)
    _write_jsonl(bdir / "services.jsonl", services)
    _write_jsonl(bdir / "professionals.jsonl", professionals)
    _write_jsonl(bdir / "appointments.jsonl", appointments)
    atomic_write_json(
        bdir / "manifest.json",
        {
            "batch_id": batch_id,
            "mode": "initial" if "lote1" in batch_id else "incremental",
            "status": "READY",
            "schema_version": "1.0.0",
            "row_counts": {
                "appointments": len(appointments),
                "clinics": len(clinics),
                "professionals": len(professionals),
                "services": len(services),
            },
            "files": {
                "appointments": "appointments.jsonl",
                "clinics": "clinics.jsonl",
                "professionals": "professionals.jsonl",
                "services": "services.jsonl",
            },
        },
    )


@pytest.fixture(scope="module")
def control_pipeline_env(tmp_path_factory):
    """Ejecuta Lote 1 + Lote 2 del conjunto de control (control_dataset.sql) y expone Spark SQL."""
    import os

    datalake = tmp_path_factory.mktemp("control_lake")
    for z in ("raw", "staging", "quarantine", "warehouse", "control"):
        (datalake / z).mkdir(parents=True, exist_ok=True)

    prev_datalake = os.environ.get("DATALAKE_PATH")
    os.environ["DATALAKE_PATH"] = str(datalake)

    # Evitar modificar el catálogo Hive oficial durante la prueba aislada en tmp_path
    import hive_catalog
    orig_sync = hive_catalog.sync_warehouse_catalog
    hive_catalog.sync_warehouse_catalog = lambda *_a, **_kw: None

    clinics = [
        {"clinic_id": 1, "clinic_name": "clínica central", "clinic_timezone": "America/Costa_Rica", "is_active": True, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
        {"clinic_id": 2, "clinic_name": "clínica del este", "clinic_timezone": "America/Costa_Rica", "is_active": True, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
        {"clinic_id": 3, "clinic_name": "clínica del norte", "clinic_timezone": "America/Costa_Rica", "is_active": True, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
    ]
    services = [
        {"clinic_id": 1, "clinic_service_id": 11, "service_id": 1, "service_name": "consulta general", "specialty_id": 1, "specialty_name": "medicina general", "duration_minutes": 30, "is_active": True, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
        {"clinic_id": 2, "clinic_service_id": 21, "service_id": 2, "service_name": "consulta pediatría", "specialty_id": 2, "specialty_name": "pediatría", "duration_minutes": 40, "is_active": True, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
        {"clinic_id": 3, "clinic_service_id": 31, "service_id": 3, "service_name": "consulta cardiología", "specialty_id": 3, "specialty_name": "cardiología", "duration_minutes": 45, "is_active": True, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
    ]
    profs_lote1 = [
        {"clinic_id": 1, "clinic_professional_id": 10, "professional_id": 1, "license_id": "MED-CTL-01", "professional_name": "dra. maría rojas", "primary_specialty_id": 1, "primary_specialty_name": "medicina general", "is_active": True, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
        {"clinic_id": 2, "clinic_professional_id": 20, "professional_id": 2, "license_id": "MED-CTL-02", "professional_name": "dr. carlos vega", "primary_specialty_id": 2, "primary_specialty_name": "pediatría", "is_active": True, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
        {"clinic_id": 3, "clinic_professional_id": 30, "professional_id": 3, "license_id": "MED-CTL-03", "professional_name": "dra. laura jiménez", "primary_specialty_id": 3, "primary_specialty_name": "cardiología", "is_active": True, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
        {"clinic_id": 3, "clinic_professional_id": 31, "professional_id": 4, "license_id": "MED-CTL-04", "professional_name": "dr. diego salas", "primary_specialty_id": 3, "primary_specialty_name": "cardiología", "is_active": True, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
    ]
    profs_lote2 = [
        {**profs_lote1[0], "primary_specialty_id": 3, "primary_specialty_name": "cardiología", "updated_at": "2026-11-01T00:00:00Z"},
        profs_lote1[1],
        profs_lote1[2],
        profs_lote1[3],
    ]

    citas_lote1 = [
        {"clinic_id": 1, "appointment_id": 101, "previous_appointment_id": None, "clinic_professional_id": 10, "clinic_service_id": 11, "appointment_status_id": 2, "status_name": "atendida", "scheduled_start_at": "2026-10-02T14:00:00Z", "scheduled_end_at": "2026-10-02T14:30:00Z", "created_at": "2026-10-01T14:00:00Z", "updated_at": "2026-10-02T14:40:00Z", "version": 2, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 1, "appointment_id": 102, "previous_appointment_id": None, "clinic_professional_id": 10, "clinic_service_id": 11, "appointment_status_id": 3, "status_name": "ausente", "scheduled_start_at": "2026-10-04T14:00:00Z", "scheduled_end_at": "2026-10-04T14:30:00Z", "created_at": "2026-10-02T14:00:00Z", "updated_at": "2026-10-04T14:40:00Z", "version": 2, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 1, "appointment_id": 103, "previous_appointment_id": None, "clinic_professional_id": 10, "clinic_service_id": 11, "appointment_status_id": 5, "status_name": "reprogramada", "scheduled_start_at": "2026-10-05T14:00:00Z", "scheduled_end_at": "2026-10-05T14:30:00Z", "created_at": "2026-10-03T14:00:00Z", "updated_at": "2026-10-04T14:00:00Z", "version": 2, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 1, "appointment_id": 104, "previous_appointment_id": 103, "clinic_professional_id": 10, "clinic_service_id": 11, "appointment_status_id": 2, "status_name": "atendida", "scheduled_start_at": "2026-10-06T14:00:00Z", "scheduled_end_at": "2026-10-06T14:30:00Z", "created_at": "2026-10-04T14:00:00Z", "updated_at": "2026-10-06T14:40:00Z", "version": 2, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 1, "appointment_id": 105, "previous_appointment_id": None, "clinic_professional_id": 10, "clinic_service_id": 11, "appointment_status_id": 4, "status_name": "cancelada", "scheduled_start_at": "2026-10-06T16:00:00Z", "scheduled_end_at": "2026-10-06T16:30:00Z", "created_at": "2026-10-05T16:00:00Z", "updated_at": "2026-10-06T12:00:00Z", "version": 2, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
    ]

    citas_lote2 = [
        {"clinic_id": 1, "appointment_id": 106, "previous_appointment_id": None, "clinic_professional_id": 10, "clinic_service_id": 11, "appointment_status_id": 2, "status_name": "atendida", "scheduled_start_at": "2026-11-03T14:00:00Z", "scheduled_end_at": "2026-11-03T14:30:00Z", "created_at": "2026-11-02T14:00:00Z", "updated_at": "2026-11-03T14:40:00Z", "version": 2, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 1, "appointment_id": 107, "previous_appointment_id": None, "clinic_professional_id": 10, "clinic_service_id": 11, "appointment_status_id": 1, "status_name": "reservada", "scheduled_start_at": "2026-11-05T14:00:00Z", "scheduled_end_at": "2026-11-05T14:30:00Z", "created_at": "2026-11-03T14:00:00Z", "updated_at": "2026-11-03T14:00:00Z", "version": 1, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 2, "appointment_id": 201, "previous_appointment_id": None, "clinic_professional_id": 20, "clinic_service_id": 21, "appointment_status_id": 4, "status_name": "cancelada", "scheduled_start_at": "2026-11-06T14:00:00Z", "scheduled_end_at": "2026-11-06T14:40:00Z", "created_at": "2026-11-05T14:00:00Z", "updated_at": "2026-11-06T10:00:00Z", "version": 2, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 2, "appointment_id": 201, "previous_appointment_id": None, "clinic_professional_id": 20, "clinic_service_id": 21, "appointment_status_id": 4, "status_name": "cancelada", "scheduled_start_at": "2026-11-06T14:00:00Z", "scheduled_end_at": "2026-11-06T14:40:00Z", "created_at": "2026-11-05T14:00:00Z", "updated_at": "2026-11-06T10:00:00Z", "version": 2, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 2, "appointment_id": 201, "previous_appointment_id": None, "clinic_professional_id": 20, "clinic_service_id": 21, "appointment_status_id": 1, "status_name": "reservada", "scheduled_start_at": "2026-11-06T14:00:00Z", "scheduled_end_at": "2026-11-06T14:40:00Z", "created_at": "2026-11-05T14:00:00Z", "updated_at": "2026-11-05T14:00:00Z", "version": 1, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 2, "appointment_id": 202, "previous_appointment_id": None, "clinic_professional_id": 20, "clinic_service_id": 21, "appointment_status_id": 3, "status_name": "ausente", "scheduled_start_at": "2026-11-08T14:00:00Z", "scheduled_end_at": "2026-11-08T14:40:00Z", "created_at": "2026-11-06T14:00:00Z", "updated_at": "2026-11-08T15:00:00Z", "version": 2, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 3, "appointment_id": 301, "previous_appointment_id": None, "clinic_professional_id": 30, "clinic_service_id": 31, "appointment_status_id": 1, "status_name": "reservada", "scheduled_start_at": "2026-12-02T14:00:00Z", "scheduled_end_at": "2026-12-02T14:45:00Z", "created_at": "2026-12-01T14:00:00Z", "updated_at": "2026-12-01T14:00:00Z", "version": 1, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 3, "appointment_id": 302, "previous_appointment_id": None, "clinic_professional_id": 31, "clinic_service_id": 31, "appointment_status_id": 5, "status_name": "reprogramada", "scheduled_start_at": "2026-12-03T14:00:00Z", "scheduled_end_at": "2026-12-03T14:45:00Z", "created_at": "2026-12-02T14:00:00Z", "updated_at": "2026-12-02T18:00:00Z", "version": 2, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 1, "appointment_id": 901, "previous_appointment_id": None, "clinic_professional_id": 10, "clinic_service_id": 11, "appointment_status_id": 9, "status_name": "estado_falso", "scheduled_start_at": "2026-11-10T14:00:00Z", "scheduled_end_at": "2026-11-10T14:00:00Z", "created_at": "2026-11-09T14:00:00Z", "updated_at": "2026-11-09T14:00:00Z", "version": 1, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
        {"clinic_id": 2, "appointment_id": 902, "previous_appointment_id": None, "clinic_professional_id": 20, "clinic_service_id": 9999, "appointment_status_id": 1, "status_name": "reservada", "scheduled_start_at": "2026-11-11T14:00:00Z", "scheduled_end_at": "2026-11-11T14:30:00Z", "created_at": "2026-11-10T14:00:00Z", "updated_at": "2026-11-10T14:00:00Z", "version": 1, "is_blocked": False, "clinic_timezone": "America/Costa_Rica"},
    ]

    _build_raw_batch(datalake / "raw", "batch_ctl_lote1", clinics, services, profs_lote1, citas_lote1)
    transform_batch("batch_ctl_lote1")
    validate_staging_batch("batch_ctl_lote1")
    publish_batch("batch_ctl_lote1")

    _build_raw_batch(datalake / "raw", "batch_ctl_lote2", clinics, services, profs_lote2, citas_lote2)
    transform_batch("batch_ctl_lote2")
    validate_staging_batch("batch_ctl_lote2")
    publish_batch("batch_ctl_lote2")

    expected = json.loads((_locate_dir("datasets") / "control_expected.json").read_text(encoding="utf-8"))
    queries_dir = _locate_dir("queries")

    spark = (
        SparkSession.builder.master("local[1]")
        .appName("test_ca6_conciliacion_control")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    for tbl in ("fact_citas", "dim_clinica", "dim_profesional", "dim_servicio", "dim_fecha"):
        spark.read.parquet(str(datalake / "warehouse" / tbl)).createOrReplaceTempView(tbl)

    yield {"spark": spark, "datalake": datalake, "expected": expected, "queries_dir": queries_dir}

    spark.stop()
    hive_catalog.sync_warehouse_catalog = orig_sync
    if prev_datalake is None:
        os.environ.pop("DATALAKE_PATH", None)
    else:
        os.environ["DATALAKE_PATH"] = prev_datalake


def _run_query(env, filename: str):
    sql_text = (env["queries_dir"] / filename).read_text(encoding="utf-8").replace("default.", "").strip().rstrip(";")
    return env["spark"].sql(sql_text)


def test_total_hechos_publicados_concilia(control_pipeline_env):
    total = control_pipeline_env["spark"].sql("SELECT COUNT(*) AS c FROM fact_citas").first()["c"]
    assert total == control_pipeline_env["expected"]["totales_hechos_esperados"]


def test_cuarentena_contiene_dos_invalidos_con_motivos(control_pipeline_env):
    q_df = control_pipeline_env["spark"].read.parquet(
        str(control_pipeline_env["datalake"] / "quarantine" / "batch_ctl_lote2" / "rejected_appointments")
    )
    rows = {r["appointment_id"]: r["rejection_reason"] for r in q_df.collect()}
    assert len(rows) == control_pipeline_env["expected"]["totales_cuarentena_esperados"]
    for item in control_pipeline_env["expected"]["cuarentena_esperada"]:
        for motivo in item["motivos_esperados"]:
            assert motivo in rows[item["appointment_id"]]


def test_version_atrasada_no_revierte_estado_201(control_pipeline_env):
    row = control_pipeline_env["spark"].sql(
        "SELECT status_name, version FROM fact_citas WHERE clinic_id = 2 AND appointment_id = 201"
    ).first()
    exp = control_pipeline_env["expected"]["version_atrasada_esperada"]
    assert row["status_name"] == exp["status_name"]
    assert row["version"] == exp["version"]


def test_reprogramacion_conserva_vinculo_y_anticipacion_propia(control_pipeline_env):
    rows = {
        r["appointment_id"]: r
        for r in control_pipeline_env["spark"].sql(
            "SELECT appointment_id, previous_appointment_id, status_name, anticipacion_horas FROM fact_citas WHERE appointment_id IN (103, 104)"
        ).collect()
    }
    exp = control_pipeline_env["expected"]["reprogramacion_esperada"]
    assert rows[103]["status_name"] == exp["cita_original_estado"]
    assert rows[104]["previous_appointment_id"] == exp["previous_appointment_id"]
    assert rows[104]["status_name"] == exp["cita_nueva_estado"]
    assert rows[104]["anticipacion_horas"] == pytest.approx(exp["cita_nueva_anticipacion_horas"])


def test_scd2_asocia_citas_anteriores_y_posteriores_correctamente(control_pipeline_env):
    rows = {
        r["appointment_id"]: r["primary_specialty_name"]
        for r in control_pipeline_env["spark"].sql(
            """
            SELECT f.appointment_id, dp.primary_specialty_name
            FROM fact_citas f
            JOIN dim_profesional dp ON f.profesional_sk = dp.profesional_sk
            WHERE f.clinic_id = 1 AND f.clinic_professional_id = 10
            """
        ).collect()
    }
    exp = control_pipeline_env["expected"]["scd2_esperado"]
    for aid in exp["citas_con_v1_medicina_general"]:
        assert rows[aid] == "medicina general"
    for aid in exp["citas_con_v2_cardiologia"]:
        assert rows[aid] == "cardiología"


def test_periodo_vacio_devuelve_cero_filas(control_pipeline_env):
    df = _run_query(control_pipeline_env, "citas_estado.sql")
    assert df.filter("anio_mes = '2026-09'").count() == 0


def test_indicador_a_citas_por_estado_clinica1_octubre(control_pipeline_env):
    df = _run_query(control_pipeline_env, "citas_estado.sql").filter("clinic_id = 1 AND anio_mes = '2026-10'")
    counts = {r["estado"]: r["cantidad_citas"] for r in df.groupBy("estado").sum("cantidad_citas").withColumnRenamed("sum(cantidad_citas)", "cantidad_citas").collect()}
    assert counts == {"atendida": 2, "ausente": 1, "cancelada": 1, "reprogramada": 1}


def test_indicador_b_tasa_ausentismo_clinica1_octubre(control_pipeline_env):
    df = _run_query(control_pipeline_env, "tasa_ausentismo.sql").filter("clinic_id = 1 AND anio_mes = '2026-10'")
    agg = df.agg({"citas_ausentes": "sum", "citas_evaluadas": "sum"}).first()
    tasa = 100.0 * agg["sum(citas_ausentes)"] / agg["sum(citas_evaluadas)"]
    assert tasa == pytest.approx(33.3333, abs=0.01)


def test_indicador_c_tasa_cancelacion_excluye_reprogramada(control_pipeline_env):
    df = _run_query(control_pipeline_env, "tasa_cancelacion.sql").filter("clinic_id = 1 AND anio_mes = '2026-10'")
    agg = df.agg({"citas_canceladas": "sum", "citas_evaluadas": "sum"}).first()
    assert agg["sum(citas_evaluadas)"] == 4  # excluye cita 103 reprogramada
    assert (100.0 * agg["sum(citas_canceladas)"] / agg["sum(citas_evaluadas)"]) == pytest.approx(25.0)


def test_indicador_d_anticipacion_promedio_excluye_reprogramada(control_pipeline_env):
    df = _run_query(control_pipeline_env, "anticipacion_promedio.sql").filter("clinic_id = 1 AND anio_mes = '2026-10'")
    total_citas = df.agg({"citas_incluidas": "sum"}).first()["sum(citas_incluidas)"]
    assert total_citas == 4
    weighted = sum(r["citas_incluidas"] * r["anticipacion_promedio_horas"] for r in df.collect()) / total_citas
    assert weighted == pytest.approx(36.0)


def test_denominador_nulo_ausentismo_devuelve_null_no_cero(control_pipeline_env):
    df = _run_query(control_pipeline_env, "tasa_ausentismo.sql").filter("clinic_id = 3 AND anio_mes = '2026-12'")
    rows = df.collect()
    assert len(rows) == 2
    for r in rows:
        assert r["citas_evaluadas"] == 0
        assert r["tasa_ausentismo_pct"] is None


def test_denominador_nulo_cancelacion_solo_reprogramada_devuelve_null(control_pipeline_env):
    df = _run_query(control_pipeline_env, "tasa_cancelacion.sql").filter(
        "clinic_id = 3 AND anio_mes = '2026-12' AND profesional = 'dr. diego salas'"
    )
    row = df.first()
    assert row["citas_evaluadas"] == 0
    assert row["tasa_cancelacion_pct"] is None
