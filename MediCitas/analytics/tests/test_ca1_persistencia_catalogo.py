"""CA1 / E2-7 / E2-11: Verificación de catálogo persistente en Hive Metastore y Superset.

Comprueba que una sesión nueva de Spark SQL (sin crear vistas temporales) puede
consultar por nombre las 5 tablas estrella registradas en Hive Metastore y que
Apache Superset conserva su configuración y dashboard operativo.
"""

from __future__ import annotations

import json
import os
import urllib.request

import pytest
from pyspark.sql import SparkSession

HIVE_METASTORE_URI = os.environ.get("HIVE_METASTORE_URI", "thrift://hive-metastore:9083")
SUPERSET_URL = os.environ.get("SUPERSET_URL", "http://superset:8088")
SUPERSET_ADMIN_USER = os.environ.get("SUPERSET_ADMIN_USER", "admin")
SUPERSET_ADMIN_PASSWORD = os.environ.get("SUPERSET_ADMIN_PASSWORD", "admin")


@pytest.fixture(scope="module")
def hive_spark():
    spark = (
        SparkSession.builder.master("local[1]")
        .appName("test_ca1_persistencia_catalogo")
        .config("hive.metastore.uris", HIVE_METASTORE_URI)
        .config("spark.sql.catalogImplementation", "hive")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.ui.enabled", "false")
        .enableHiveSupport()
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    yield spark
    spark.stop()


def test_ca1_tablas_estrella_registradas_en_hive_metastore(hive_spark):
    tables = {r["tableName"] for r in hive_spark.sql("SHOW TABLES IN default").collect()}
    expected = {"dim_fecha", "dim_clinica", "dim_profesional", "dim_servicio", "fact_citas"}
    assert expected.issubset(tables), f"Faltan tablas en Hive Metastore: {expected - tables}"


@pytest.mark.parametrize(
    "table_name",
    ["dim_fecha", "dim_clinica", "dim_profesional", "dim_servicio", "fact_citas"],
)
def test_ca1_tabla_consultable_en_sesion_nueva_sin_vistas_temporales(hive_spark, table_name):
    count = hive_spark.sql(f"SELECT COUNT(*) AS c FROM default.{table_name}").first()["c"]
    assert count > 0, f"La tabla registrada default.{table_name} no contiene registros."


def test_ca1_superset_saludable_y_con_dashboard_importado():
    # 1. Healthcheck
    with urllib.request.urlopen(f"{SUPERSET_URL}/health", timeout=10) as resp:
        assert resp.status == 200

    # 2. Login admin
    login_req = urllib.request.Request(
        f"{SUPERSET_URL}/api/v1/security/login",
        data=json.dumps(
            {
                "username": SUPERSET_ADMIN_USER,
                "password": SUPERSET_ADMIN_PASSWORD,
                "provider": "db",
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(login_req, timeout=10) as resp:
        token = json.loads(resp.read().decode("utf-8"))["access_token"]

    # 3. Verificar dashboard importado
    dash_req = urllib.request.Request(
        f"{SUPERSET_URL}/api/v1/dashboard/",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(dash_req, timeout=10) as resp:
        dashboards = json.loads(resp.read().decode("utf-8")).get("result", [])
    assert len(dashboards) >= 1, "Superset no tiene ningún dashboard importado."
