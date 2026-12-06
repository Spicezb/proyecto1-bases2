"""Inicializa conexión y datasets de Superset cuando Hive publica el DW."""

import os
import time

from pyhive import hive
from superset.app import create_app
from superset import db

EXPECTED_TABLES = {
    "dim_fecha",
    "dim_clinica",
    "dim_profesional",
    "dim_servicio",
    "fact_citas",
}

HOST = os.getenv("SPARK_THRIFT_HOST", "spark-thrift")
PORT = int(os.getenv("SPARK_THRIFT_PORT", "10000"))

# Esperar a que Spark publique las tablas del Data Warehouse.
deadline = time.time() + int(
    os.getenv("DW_BOOTSTRAP_TIMEOUT_SECONDS", "1200")
)

last_error = None

while time.time() < deadline:
    try:
        connection = hive.connect(
            host=HOST,
            port=PORT,
            database="default",
            auth="NONE",
        )

        cursor = connection.cursor()
        cursor.execute("SHOW TABLES")

        available = {row[1] for row in cursor.fetchall()}

        cursor.close()
        connection.close()

        if EXPECTED_TABLES.issubset(available):
            break

        last_error = RuntimeError(
            f"Tablas aún no publicadas: "
            f"{sorted(EXPECTED_TABLES - available)}"
        )

    except Exception as exc:
        last_error = exc

    time.sleep(10)

else:
    raise RuntimeError(
        f"El DW no quedó disponible dentro del tiempo esperado: "
        f"{last_error}"
    )

app = create_app()

with app.app_context():

    from superset.models.core import Database
    from superset.connectors.sqla.models import SqlaTable

    name = os.getenv(
        "SUPERSET_DW_NAME",
        "MediCitas Data Warehouse",
    )

    uri = os.getenv(
        "SUPERSET_DW_URI",
        "hive://spark-thrift:10000/default",
    )

    database = (
        db.session.query(Database)
        .filter_by(database_name=name)
        .one_or_none()
    )

    if database is None:
        database = Database(database_name=name)

    database.sqlalchemy_uri = uri
    database.expose_in_sqllab = True
    database.allow_run_async = False

    db.session.add(database)
    db.session.commit()

    for table_name in sorted(EXPECTED_TABLES):

        dataset = (
            db.session.query(SqlaTable)
            .filter_by(
                table_name=table_name,
                schema="default",
                database_id=database.id,
            )
            .one_or_none()
        )

        if dataset is None:
            dataset = SqlaTable(
                table_name=table_name,
                schema="default",
                database=database,
                is_managed_externally=True,
            )

            db.session.add(dataset)
            db.session.commit()

        dataset.fetch_metadata()
        db.session.commit()

    print(
        f"Superset conectado a {name}; datasets: "
        f"{', '.join(sorted(EXPECTED_TABLES))}"
    )