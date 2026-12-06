"""Pruebas unitarias de esquemas explícitos PySpark y normalización de datos."""

import pytest
from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import BooleanType, DoubleType, IntegerType, LongType, StringType, TimestampType

import schemas
from transform_spark import normalize_timezone_col


@pytest.fixture(scope="module")
def spark():
    session = (
        SparkSession.builder.master("local[1]")
        .appName("test_schemas_y_normalizacion")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    session.sparkContext.setLogLevel("ERROR")
    yield session
    session.stop()


def test_raw_appointments_schema_tiene_columnas_clave():
    names = set(schemas.RAW_APPOINTMENTS_SCHEMA.fieldNames())
    expected = {
        "clinic_id",
        "appointment_id",
        "previous_appointment_id",
        "clinic_professional_id",
        "clinic_service_id",
        "appointment_status_id",
        "status_name",
        "scheduled_start_at",
        "scheduled_end_at",
        "created_at",
        "updated_at",
        "version",
        "is_blocked",
        "clinic_timezone",
    }
    assert expected == names


def test_raw_appointments_fechas_son_string_para_cuarentena():
    fields = {f.name: f.dataType for f in schemas.RAW_APPOINTMENTS_SCHEMA.fields}
    for col in ("scheduled_start_at", "scheduled_end_at", "created_at", "updated_at"):
        assert isinstance(fields[col], StringType)


def test_raw_clinics_schema_campos_esperados():
    assert set(schemas.RAW_CLINICS_SCHEMA.fieldNames()) == {
        "clinic_id",
        "clinic_name",
        "clinic_timezone",
        "is_active",
        "created_at",
        "updated_at",
    }


def test_raw_professionals_schema_incluye_especialidad_scd2():
    names = set(schemas.RAW_PROFESSIONALS_SCHEMA.fieldNames())
    assert "primary_specialty_id" in names
    assert "primary_specialty_name" in names
    assert "identification" not in names
    assert "email" not in names


def test_raw_services_schema_campos_esperados():
    names = set(schemas.RAW_SERVICES_SCHEMA.fieldNames())
    assert {"clinic_id", "clinic_service_id", "service_name", "duration_minutes", "is_active"} <= names


def test_dim_profesional_scd2_schema_columnas_y_tipos():
    fields = {f.name: f.dataType for f in schemas.DIM_PROFESIONAL_SCD2_SCHEMA.fields}
    assert isinstance(fields["profesional_sk"], LongType)
    assert isinstance(fields["version_num"], IntegerType)
    assert isinstance(fields["valid_from"], TimestampType)
    assert isinstance(fields["valid_to"], TimestampType)
    assert isinstance(fields["is_current"], BooleanType)
    assert isinstance(fields["attr_hash"], StringType)


def test_fact_citas_schema_columnas_y_tipos():
    fields = {f.name: f.dataType for f in schemas.FACT_CITAS_SCHEMA.fields}
    assert isinstance(fields["clinica_sk"], LongType)
    assert isinstance(fields["profesional_sk"], LongType)
    assert isinstance(fields["servicio_sk"], LongType)
    assert isinstance(fields["fecha_creacion_sk"], IntegerType)
    assert isinstance(fields["fecha_atencion_sk"], IntegerType)
    assert isinstance(fields["duracion_minutos"], DoubleType)
    assert isinstance(fields["anticipacion_horas"], DoubleType)
    assert isinstance(fields["es_reprogramada"], BooleanType)
    assert isinstance(fields["anio_mes"], StringType)


def test_valid_statuses_cubre_cinco_estados_oficiales():
    assert set(schemas.VALID_STATUSES) == {
        "reservada",
        "atendida",
        "ausente",
        "cancelada",
        "reprogramada",
    }


@pytest.mark.parametrize(
    "entrada,esperado",
    [
        ("america/costa_rica", "America/Costa_Rica"),
        ("AMERICA/COSTA_RICA", "America/Costa_Rica"),
        ("  america/costa_rica  ", "America/Costa_Rica"),
        ("utc", "UTC"),
        ("UTC", "UTC"),
        ("", "UTC"),
        (None, "UTC"),
        ("America/Mexico_City", "America/Mexico_City"),
    ],
)
def test_normalize_timezone_col(spark, entrada, esperado):
    df = spark.createDataFrame([(entrada,)], schema="tz string")
    result = df.select(normalize_timezone_col(F.col("tz")).alias("norm")).first()["norm"]
    assert result == esperado
