
"""Inicializa el Data Warehouse, vistas analíticas, usuarios y reglas RLS."""

import os
import time
from pathlib import Path

from pyhive import hive
from superset.app import create_app
from superset import db, security_manager


# ---------------------------------------------------------------------
# Configuración del Data Warehouse
# ---------------------------------------------------------------------

EXPECTED_TABLES = {
    "dim_fecha",
    "dim_clinica",
    "dim_profesional",
    "dim_servicio",
    "fact_citas",
}

HOST = os.getenv("SPARK_THRIFT_HOST", "spark-thrift")
PORT = int(os.getenv("SPARK_THRIFT_PORT", "10000"))

QUERY_DIR = Path(
    os.getenv("SUPERSET_QUERY_DIR", "/app/queries")
)


# ---------------------------------------------------------------------
# Vistas analíticas
# ---------------------------------------------------------------------

# Nombre de la vista Spark SQL: archivo SQL correspondiente.
ANALYTIC_VIEWS = {
    "vw_citas_estado": "citas_estado.sql",
    "vw_tasa_ausentismo": "tasa_ausentismo.sql",
    "vw_tasa_cancelacion": "tasa_cancelacion.sql",
    "vw_anticipacion_promedio": "anticipacion_promedio.sql",
}

ALL_DATASETS = EXPECTED_TABLES | set(ANALYTIC_VIEWS)

# Tablas y vistas a las que se les aplicará RLS.
RLS_TABLES = {
    "dim_clinica",
    "dim_profesional",
    "dim_servicio",
    "fact_citas",
    *ANALYTIC_VIEWS.keys(),
}


# ---------------------------------------------------------------------
# Usuarios de prueba
# ---------------------------------------------------------------------

TEST_USERS = [
    {
        "username": os.getenv("TEST_CLINIC_A_USERNAME", "clinica_a"),
        "password": os.environ["TEST_CLINIC_A_PASSWORD"],
        "email": "clinica_a@medicitas.local",
        "role_name": "Clinica_A",
        "clinic_id": int(os.getenv("TEST_CLINIC_A_ID", "1")),
    },
    {
        "username": os.getenv("TEST_CLINIC_B_USERNAME", "clinica_b"),
        "password": os.environ["TEST_CLINIC_B_PASSWORD"],
        "email": "clinica_b@medicitas.local",
        "role_name": "Clinica_B",
        "clinic_id": int(os.getenv("TEST_CLINIC_B_ID", "2")),
    },
]

if TEST_USERS[0]["clinic_id"] == TEST_USERS[1]["clinic_id"]:
    raise ValueError(
        "Las dos clínicas de prueba deben tener IDs diferentes."
    )

if TEST_USERS[0]["username"] == TEST_USERS[1]["username"]:
    raise ValueError(
        "Los usuarios de prueba deben tener nombres diferentes."
    )


# ---------------------------------------------------------------------
# Esperar a que Spark publique las tablas del Data Warehouse
# ---------------------------------------------------------------------

def wait_for_warehouse():
    """Espera hasta que las tablas base estén disponibles en Spark SQL."""

    timeout = int(
        os.getenv("DW_BOOTSTRAP_TIMEOUT_SECONDS", "1200")
    )

    deadline = time.time() + timeout
    last_error = None

    while time.time() < deadline:
        connection = None
        cursor = None

        try:
            connection = hive.connect(
                host=HOST,
                port=PORT,
                database="default",
                auth="NONE",
            )

            cursor = connection.cursor()
            cursor.execute("SHOW TABLES")

            available = {
                row[1] for row in cursor.fetchall()
            }

            missing = EXPECTED_TABLES - available

            if not missing:
                print(
                    "Las tablas base del Data Warehouse "
                    "están disponibles."
                )
                return

            last_error = RuntimeError(
                f"Tablas aún no publicadas: {sorted(missing)}"
            )

        except Exception as exc:
            last_error = exc

        finally:
            if cursor is not None:
                cursor.close()

            if connection is not None:
                connection.close()

        time.sleep(10)

    raise RuntimeError(
        "El Data Warehouse no quedó disponible dentro "
        f"del tiempo esperado: {last_error}"
    )


# ---------------------------------------------------------------------
# Crear vistas analíticas en Spark SQL
# ---------------------------------------------------------------------

def create_analytic_views():
    """
    Lee las consultas SQL versionadas en el repositorio
    y las publica como vistas en Spark SQL.
    """

    connection = hive.connect(
        host=HOST,
        port=PORT,
        database="default",
        auth="NONE",
    )

    cursor = connection.cursor()

    try:
        for view_name, filename in ANALYTIC_VIEWS.items():

            sql_path = QUERY_DIR / filename

            if not sql_path.is_file():
                raise FileNotFoundError(
                    "No se encontró la consulta analítica requerida: "
                    f"{sql_path}"
                )

            query_sql = sql_path.read_text(
                encoding="utf-8"
            ).strip()

            if not query_sql:
                raise ValueError(
                    f"La consulta {filename} está vacía."
                )

            # Eliminar el punto y coma final para poder
            # utilizar la consulta dentro de CREATE VIEW.
            query_sql = query_sql.rstrip().removesuffix(";")

            statement = (
                f"CREATE OR REPLACE VIEW default.{view_name} AS\n"
                f"{query_sql}"
            )

            cursor.execute(statement)

            print(
                f"Vista Spark SQL publicada: default.{view_name}"
            )

    finally:
        cursor.close()
        connection.close()


# ---------------------------------------------------------------------
# Roles y permisos
# ---------------------------------------------------------------------

def get_or_create_role(role_name):
    """Obtiene un rol existente o crea uno nuevo."""

    role = security_manager.find_role(role_name)

    if role is None:
        role = security_manager.add_role(role_name)

    if role is None:
        raise RuntimeError(
            f"No se pudo crear el rol {role_name}"
        )

    return role


def grant_dataset_access(role, datasets):
    """Concede acceso a los datasets autorizados."""

    for dataset in datasets.values():

        permission = security_manager.add_permission_view_menu(
            "datasource_access",
            dataset.perm,
        )

        security_manager.add_permission_role(
            role,
            permission,
        )

    db.session.commit()

    print(
        f"Acceso a datasets configurado para {role.name}"
    )


# ---------------------------------------------------------------------
# Usuarios
# ---------------------------------------------------------------------

def get_or_create_user(config, gamma_role, clinic_role):
    """Crea el usuario de prueba o actualiza sus roles."""

    username = config["username"]

    user = security_manager.find_user(
        username=username
    )

    if user is None:

        created = security_manager.add_user(
            username=username,
            first_name="Usuario",
            last_name=config["role_name"],
            email=config["email"],
            role=gamma_role,
            password=config["password"],
        )

        if not created:
            raise RuntimeError(
                f"No se pudo crear el usuario {username}"
            )

        user = security_manager.find_user(
            username=username
        )

    if user is None:
        raise RuntimeError(
            f"No se pudo recuperar el usuario {username}"
        )

    # Mantener exclusivamente Gamma y el rol de su clínica.
    user.roles = [
        gamma_role,
        clinic_role,
    ]

    return user


# ---------------------------------------------------------------------
# Seguridad por filas (RLS)
# ---------------------------------------------------------------------

def create_or_update_rls(config, datasets):
    """Crea o actualiza las reglas RLS de una clínica."""

    role = security_manager.find_role(
        config["role_name"]
    )

    if role is None:
        raise RuntimeError(
            f"No existe el rol {config['role_name']}"
        )

    from superset.connectors.sqla.models import (
        RowLevelSecurityFilter
    )

    clinic_id = config["clinic_id"]

    for table_name in sorted(RLS_TABLES):

        dataset = datasets.get(table_name)

        if dataset is None:
            raise RuntimeError(
                f"No se encontró el dataset {table_name}"
            )

        if "clinic_id" not in dataset.column_names:
            raise RuntimeError(
                f"El dataset {table_name} no contiene clinic_id. "
                "No se puede aplicar la regla RLS."
            )

        rule_name = (
            f"MediCitas_RLS_{config['username']}_{table_name}"
        )

        rule = (
            db.session.query(RowLevelSecurityFilter)
            .filter_by(name=rule_name)
            .one_or_none()
        )

        if rule is None:
            rule = RowLevelSecurityFilter(
                name=rule_name
            )

        rule.description = (
            f"Restringe {table_name} a la clínica {clinic_id}"
        )

        rule.filter_type = "Regular"
        rule.clause = f"clinic_id = {clinic_id}"
        rule.group_key = None

        # Asociar exclusivamente el dataset y el rol correspondientes.
        rule.tables = [dataset]
        rule.roles = [role]

        db.session.add(rule)

    db.session.commit()

    print(
        f"Reglas RLS configuradas para {config['username']} "
        f"(clinic_id={clinic_id})"
    )


# ---------------------------------------------------------------------
# Inicialización principal
# ---------------------------------------------------------------------

# 1. Esperar las tablas base publicadas por el ETL inicial.
wait_for_warehouse()

# 2. Crear las cuatro vistas analíticas en Spark SQL.
create_analytic_views()

# 3. Inicializar Superset.
app = create_app()

with app.app_context():

    from superset.models.core import Database
    from superset.connectors.sqla.models import SqlaTable

    # -------------------------------------------------------------
    # Registrar conexión con el Data Warehouse
    # -------------------------------------------------------------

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
        database = Database(
            database_name=name
        )

    database.sqlalchemy_uri = uri
    database.expose_in_sqllab = True
    database.allow_run_async = False

    db.session.add(database)
    db.session.commit()

    # -------------------------------------------------------------
    # Registrar tablas base y vistas analíticas como datasets
    # -------------------------------------------------------------

    datasets = {}

    for table_name in sorted(ALL_DATASETS):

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
            db.session.flush()

        # Obtener las columnas y metadatos desde Spark SQL.
        dataset.fetch_metadata()

        db.session.commit()

        datasets[table_name] = dataset

    print(
        f"Superset conectado a {name}; datasets: "
        f"{', '.join(sorted(ALL_DATASETS))}"
    )

    # -------------------------------------------------------------
    # Obtener rol Gamma
    # -------------------------------------------------------------

    gamma_role = security_manager.find_role("Gamma")

    if gamma_role is None:
        raise RuntimeError(
            "No se encontró el rol Gamma. "
            "Verificá que superset init haya terminado correctamente."
        )

    # -------------------------------------------------------------
    # Crear roles, usuarios y permisos
    # -------------------------------------------------------------

    for config in TEST_USERS:

        clinic_role = get_or_create_role(
            config["role_name"]
        )

        get_or_create_user(
            config,
            gamma_role,
            clinic_role,
        )

        grant_dataset_access(
            clinic_role,
            datasets,
        )

    db.session.commit()

    # -------------------------------------------------------------
    # Configurar RLS para cada clínica
    # -------------------------------------------------------------

    for config in TEST_USERS:

        create_or_update_rls(
            config,
            datasets,
        )

    print("Inicialización de Superset completada.")

    print("Usuarios de prueba:")
    print(" - clinica_a: acceso restringido a clinic_id=1")
    print(" - clinica_b: acceso restringido a clinic_id=2")
