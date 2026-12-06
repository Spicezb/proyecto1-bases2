"""CA7 / E2-10: Verificación de aislamiento multi-tenant (RLS) y restricciones en Superset.

Usa las cuentas restringidas de clínica (`clinica_a` -> clinic_id=1 y `clinica_b` -> clinic_id=2)
para comprobar que:
  1. Cada cuenta ve exclusivamente registros de su clínica en los datasets/gráficos.
  2. Manipular parámetros/filtros intentando pedir otra clínica devuelve 0 registros.
  3. Las cuentas restringidas no pueden usar SQL Lab ni editar datasets, RLS ni conexiones.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import urllib.error
import urllib.request

import pytest

SUPERSET_URL = os.environ.get("SUPERSET_URL", "http://superset:8088")
CLINIC_A_USER = os.environ.get("TEST_CLINIC_A_USERNAME", "clinica_a")
CLINIC_A_PASS = os.environ.get("TEST_CLINIC_A_PASSWORD", "clinica_a")
CLINIC_B_USER = os.environ.get("TEST_CLINIC_B_USERNAME", "clinica_b")
CLINIC_B_PASS = os.environ.get("TEST_CLINIC_B_PASSWORD", "clinica_b")
ADMIN_USER = os.environ.get("SUPERSET_ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("SUPERSET_ADMIN_PASSWORD", "admin")


class _SupersetSession:
    """Cliente ligero con JWT + cookie jar + X-CSRFToken para probar RBAC real en Superset."""

    def __init__(self, username: str, password: str):
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        st, data = self.request("POST", "/api/v1/security/login", {"username": username, "password": password, "provider": "db"})
        assert st == 200, f"Login fallido para {username}: HTTP {st}"
        self.token = data["access_token"]
        st_csrf, csrf_data = self.request("GET", "/api/v1/security/csrf_token/")
        self.csrf_token = csrf_data.get("result") if st_csrf == 200 else None

    def request(self, method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {}
        if getattr(self, "token", None):
            headers["Authorization"] = f"Bearer {self.token}"
        if getattr(self, "csrf_token", None) and method != "GET":
            headers["X-CSRFToken"] = self.csrf_token
            headers["Referer"] = SUPERSET_URL
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{SUPERSET_URL}{path}", data=body, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="ignore")
            try:
                parsed = json.loads(raw) if raw else {}
            except Exception:
                parsed = {"raw": raw}
            return err.code, parsed


@pytest.fixture(scope="module")
def superset_ctx():
    sess_admin = _SupersetSession(ADMIN_USER, ADMIN_PASS)
    sess_a = _SupersetSession(CLINIC_A_USER, CLINIC_A_PASS)
    sess_b = _SupersetSession(CLINIC_B_USER, CLINIC_B_PASS)

    st, ds_resp = sess_admin.request("GET", "/api/v1/dataset/?q=(page_size:100)")
    assert st == 200
    datasets = {d["table_name"]: d["id"] for d in ds_resp.get("result", [])}
    assert "vw_citas_estado" in datasets, f"Falta dataset vw_citas_estado en Superset: {datasets}"

    return {
        "sess_a": sess_a,
        "sess_b": sess_b,
        "vw_citas_estado_id": datasets["vw_citas_estado"],
    }


def _query_dataset(sess: _SupersetSession, dataset_id: int, extra_filters: list[dict] | None = None) -> list[dict]:
    payload = {
        "datasource": {"id": dataset_id, "type": "table"},
        "force": True,
        "queries": [
            {
                "columns": ["clinic_id", "estado"],
                "metrics": [],
                "filters": extra_filters or [],
                "row_limit": 500,
            }
        ],
    }
    st, data = sess.request("POST", "/api/v1/chart/data", payload)
    assert st == 200, f"Error consultando /api/v1/chart/data: HTTP {st} -> {data}"
    return data["result"][0].get("data", [])


def test_ca7_clinica_a_solo_ve_clinic_id_1(superset_ctx):
    rows = _query_dataset(superset_ctx["sess_a"], superset_ctx["vw_citas_estado_id"])
    assert len(rows) > 0
    assert {r["clinic_id"] for r in rows} == {1}


def test_ca7_clinica_a_manipulando_filtro_hacia_clinica_2_no_recibe_filas(superset_ctx):
    rows = _query_dataset(
        superset_ctx["sess_a"],
        superset_ctx["vw_citas_estado_id"],
        extra_filters=[{"col": "clinic_id", "op": "==", "val": 2}],
    )
    assert rows == []


def test_ca7_clinica_b_solo_ve_clinic_id_2(superset_ctx):
    rows = _query_dataset(superset_ctx["sess_b"], superset_ctx["vw_citas_estado_id"])
    assert len(rows) > 0
    assert {r["clinic_id"] for r in rows} == {2}


def test_ca7_clinica_b_manipulando_filtro_hacia_clinica_1_no_recibe_filas(superset_ctx):
    rows = _query_dataset(
        superset_ctx["sess_b"],
        superset_ctx["vw_citas_estado_id"],
        extra_filters=[{"col": "clinic_id", "op": "==", "val": 1}],
    )
    assert rows == []


def test_ca7_cuentas_restringidas_no_pueden_ejecutar_sqllab(superset_ctx):
    for sess in (superset_ctx["sess_a"], superset_ctx["sess_b"]):
        st, _ = sess.request(
            "POST",
            "/api/v1/sqllab/execute/",
            {"database_id": 1, "sql": "SELECT * FROM default.fact_citas LIMIT 5"},
        )
        assert st in (401, 403), f"SQL Lab debería estar prohibido para cuenta de clínica (HTTP {st})"


def test_ca7_cuentas_restringidas_no_pueden_editar_datasets_rls_ni_conexiones(superset_ctx):
    for sess in (superset_ctx["sess_a"], superset_ctx["sess_b"]):
        st_ds, _ = sess.request("POST", "/api/v1/dataset/", {"table_name": "hack", "database": 1})
        st_rls, _ = sess.request("POST", "/api/v1/rowlevelsecurity/", {"name": "hack"})
        st_db, _ = sess.request("POST", "/api/v1/database/", {"database_name": "hack"})
        assert st_ds in (401, 403), f"Dataset POST devolvió {st_ds}"
        assert st_rls in (401, 403), f"RLS POST devolvió {st_rls}"
        assert st_db in (401, 403), f"Database POST devolvió {st_db}"
