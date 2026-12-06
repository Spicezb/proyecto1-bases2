"""CA2 / E2-1 / E2-2 / E2-8: Recorrido real desde API OLTP hasta el warehouse Parquet.

Crea y cancela una cita real vía API Gateway, reprograma otra cita real vía API Gateway,
ejecuta el pipeline ETL incremental completo y verifica que tanto la cancelación como
la reprogramación (conservando cita original + nueva cita con previous_appointment_id)
se reflejen correctamente en warehouse/fact_citas.
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest
from pyspark.sql import SparkSession

from common import get_control_file_path, get_zone_path, load_etl_config, read_json
from extract_oltp import extract_batch
from publish_warehouse import publish_batch
from transform_spark import transform_batch
from validate_raw import validate_raw_batch
from validate_staging import validate_staging_batch

API_URL = os.environ.get("TEST_API_URL", "http://gateway:3000")
KEYCLOAK_URL = os.environ.get("KEYCLOAK_URL", "http://keycloak:8080")


def _get_token(username: str, password: str) -> str:
    data = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": "medicitas-api",
            "username": username,
            "password": password,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{KEYCLOAK_URL}/realms/medicitas/protocol/openid-connect/token",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))["access_token"]


def _api_json(method: str, path: str, token: str, payload: dict | None = None) -> tuple[int, any]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{API_URL}{path}", data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _future_weekday(days_ahead: int) -> str:
    dt = datetime.now(timezone.utc) + timedelta(days=days_ahead)
    while dt.weekday() >= 5:
        dt += timedelta(days=1)
    return dt.strftime("%Y-%m-%d")


def _find_free_slots(token: str, prof_id: int, duration_min: int, needed: int = 3) -> tuple[str, list[str]]:
    for offset in (120, 127, 134, 141, 148):
        fecha = _future_weekday(offset)
        status, slots = _api_json(
            "GET",
            f"/api/disponibilidad/profesional?profesionalId={prof_id}&fecha={fecha}",
            token,
        )
        if status != 200 or not isinstance(slots, list):
            continue
        picks = []
        for s in slots:
            ini = datetime.fromisoformat(s["inicio"].replace("Z", "+00:00"))
            fin = datetime.fromisoformat(s["fin"].replace("Z", "+00:00"))
            cursor = ini
            while (fin - cursor).total_seconds() >= duration_min * 60 and len(picks) < needed:
                picks.append(cursor.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"))
                cursor += timedelta(minutes=duration_min)
            if len(picks) >= needed:
                return fecha, picks
    raise RuntimeError("No se encontraron suficientes espacios libres para la prueba CA2.")


def test_ca2_recorrido_real_crear_cancelar_y_reprogramar_reflejados_en_warehouse():
    token = _get_token("luis-mora", "12345")

    _, profs = _api_json("GET", "/api/profesionales", token)
    _, servs = _api_json("GET", "/api/servicios", token)
    _, pacs = _api_json("GET", "/api/pacientes", token)

    prof = next(p for p in profs if p.get("licencia") == "med-cr-001")
    serv = next(s for s in servs if s.get("nombre") == "consulta general")
    valid_pacs = [p for p in pacs if isinstance(p.get("clinicpatientid"), int)]
    pac_cancel = valid_pacs[0]["clinicpatientid"]
    pac_reprog = valid_pacs[1]["clinicpatientid"]

    fecha, slots = _find_free_slots(token, prof["id"], int(serv["duracion"]), needed=3)

    # 1. Crear cita A y cancelarla vía API
    st1, _ = _api_json(
        "POST",
        "/api/citas",
        token,
        {
            "pacienteId": pac_cancel,
            "profesionalId": prof["id"],
            "servicioId": serv["id"],
            "fechaHora": slots[0],
        },
    )
    assert st1 == 201

    # 2. Crear cita B y reprogramarla a slots[2] vía API
    st2, _ = _api_json(
        "POST",
        "/api/citas",
        token,
        {
            "pacienteId": pac_reprog,
            "profesionalId": prof["id"],
            "servicioId": serv["id"],
            "fechaHora": slots[1],
        },
    )
    assert st2 == 201

    # Obtener los IDs reales de la agenda
    _, agenda = _api_json("GET", f"/api/citas/agenda?fecha={fecha}&profesionalId={prof['id']}", token)
    cita_a = next(c for c in agenda if c["pacienteId"] == pac_cancel and c["estadoId"] == 1)
    cita_b = next(c for c in agenda if c["pacienteId"] == pac_reprog and c["estadoId"] == 1)

    st_cancel, _ = _api_json(
        "PUT",
        f"/api/citas/{cita_a['citaId']}/cancelar",
        token,
        {"motivo": "Cancelación prueba CA2"},
    )
    assert st_cancel == 200

    st_reprog, _ = _api_json(
        "PUT",
        f"/api/citas/{cita_b['citaId']}/reprogramar",
        token,
        {
            "nuevoProfesionalId": prof["id"],
            "nuevoServicioId": serv["id"],
            "nuevaFechaHora": slots[2],
        },
    )
    assert st_reprog == 200

    # 3. Ejecutar pipeline ETL incremental (o inicial si no existiera checkpoint)
    cfg = load_etl_config()
    cp = read_json(get_control_file_path(cfg, "extract_checkpoint"), default=None)
    mode = "incremental" if cp else "initial"
    manifest = extract_batch(mode=mode, safety_lag_seconds=0)
    batch_id = manifest["batch_id"]
    validate_raw_batch(batch_id)
    transform_batch(batch_id)
    validate_staging_batch(batch_id)
    publish_batch(batch_id)

    # 4. Verificar en warehouse/fact_citas que ambos recorridos conciliaron
    warehouse_facts = get_zone_path(cfg, "warehouse") / "fact_citas"
    spark = (
        SparkSession.builder.master("local[1]")
        .appName("verify_ca2_warehouse")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    try:
        df = spark.read.parquet(str(warehouse_facts))
        row_a = df.filter(f"appointment_id = {cita_a['citaId']}").first()
        assert row_a is not None
        assert row_a["status_name"] == "cancelada"
        assert row_a["version"] >= 2

        row_b_orig = df.filter(f"appointment_id = {cita_b['citaId']}").first()
        assert row_b_orig is not None
        assert row_b_orig["status_name"] == "reprogramada"
        assert row_b_orig["version"] >= 2

        row_b_new = df.filter(f"previous_appointment_id = {cita_b['citaId']}").first()
        assert row_b_new is not None
        assert row_b_new["status_name"] == "reservada"
        assert row_b_new["appointment_id"] != cita_b["citaId"]
    finally:
        spark.stop()
