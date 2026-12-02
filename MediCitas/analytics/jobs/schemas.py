"""Esquemas explícitos de PySpark (StructType) para datos crudos y modelo dimensional.

Cumple E2-5: todos los jobs trabajan con esquema explícito sin inferSchema.
Las fechas crudas se leen como StringType para que fechas malformadas no descarten
la fila completa en el parser JSON y puedan ser capturadas en cuarentena con motivo.
"""

from pyspark.sql.types import (
    BooleanType,
    DateType,
    DoubleType,
    IntegerType,
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

RAW_APPOINTMENTS_SCHEMA = StructType(
    [
        StructField("clinic_id", IntegerType(), True),
        StructField("appointment_id", IntegerType(), True),
        StructField("previous_appointment_id", IntegerType(), True),
        StructField("clinic_professional_id", IntegerType(), True),
        StructField("clinic_service_id", IntegerType(), True),
        StructField("appointment_status_id", IntegerType(), True),
        StructField("status_name", StringType(), True),
        StructField("scheduled_start_at", StringType(), True),
        StructField("scheduled_end_at", StringType(), True),
        StructField("created_at", StringType(), True),
        StructField("updated_at", StringType(), True),
        StructField("version", IntegerType(), True),
        StructField("is_blocked", BooleanType(), True),
        StructField("clinic_timezone", StringType(), True),
    ]
)

RAW_CLINICS_SCHEMA = StructType(
    [
        StructField("clinic_id", IntegerType(), True),
        StructField("clinic_name", StringType(), True),
        StructField("clinic_timezone", StringType(), True),
        StructField("is_active", BooleanType(), True),
        StructField("created_at", StringType(), True),
        StructField("updated_at", StringType(), True),
    ]
)

RAW_PROFESSIONALS_SCHEMA = StructType(
    [
        StructField("clinic_id", IntegerType(), True),
        StructField("clinic_professional_id", IntegerType(), True),
        StructField("professional_id", IntegerType(), True),
        StructField("license_id", StringType(), True),
        StructField("professional_name", StringType(), True),
        StructField("primary_specialty_id", IntegerType(), True),
        StructField("primary_specialty_name", StringType(), True),
        StructField("is_active", BooleanType(), True),
        StructField("created_at", StringType(), True),
        StructField("updated_at", StringType(), True),
    ]
)

RAW_SERVICES_SCHEMA = StructType(
    [
        StructField("clinic_id", IntegerType(), True),
        StructField("clinic_service_id", IntegerType(), True),
        StructField("service_id", IntegerType(), True),
        StructField("service_name", StringType(), True),
        StructField("specialty_id", IntegerType(), True),
        StructField("specialty_name", StringType(), True),
        StructField("duration_minutes", IntegerType(), True),
        StructField("is_active", BooleanType(), True),
        StructField("created_at", StringType(), True),
        StructField("updated_at", StringType(), True),
    ]
)

DIM_PROFESIONAL_SCD2_SCHEMA = StructType(
    [
        StructField("profesional_sk", LongType(), False),
        StructField("clinic_id", IntegerType(), False),
        StructField("clinic_professional_id", IntegerType(), False),
        StructField("professional_id", IntegerType(), True),
        StructField("license_id", StringType(), True),
        StructField("professional_name", StringType(), True),
        StructField("primary_specialty_id", IntegerType(), True),
        StructField("primary_specialty_name", StringType(), True),
        StructField("is_active", BooleanType(), True),
        StructField("version_num", IntegerType(), False),
        StructField("valid_from", TimestampType(), False),
        StructField("valid_to", TimestampType(), True),
        StructField("is_current", BooleanType(), False),
        StructField("attr_hash", StringType(), False),
    ]
)

FACT_CITAS_SCHEMA = StructType(
    [
        StructField("clinic_id", IntegerType(), False),
        StructField("appointment_id", IntegerType(), False),
        StructField("previous_appointment_id", IntegerType(), True),
        StructField("clinica_sk", LongType(), False),
        StructField("profesional_sk", LongType(), False),
        StructField("servicio_sk", LongType(), False),
        StructField("fecha_creacion_sk", IntegerType(), False),
        StructField("fecha_atencion_sk", IntegerType(), False),
        StructField("clinic_professional_id", IntegerType(), False),
        StructField("clinic_service_id", IntegerType(), False),
        StructField("appointment_status_id", IntegerType(), False),
        StructField("status_name", StringType(), False),
        StructField("scheduled_start_at", TimestampType(), False),
        StructField("scheduled_end_at", TimestampType(), False),
        StructField("created_at", TimestampType(), False),
        StructField("updated_at", TimestampType(), False),
        StructField("duracion_minutos", DoubleType(), False),
        StructField("anticipacion_horas", DoubleType(), False),
        StructField("es_reprogramada", BooleanType(), False),
        StructField("version", IntegerType(), False),
        StructField("last_batch_id", StringType(), False),
        StructField("anio_mes", StringType(), False),
    ]
)

VALID_STATUSES = ["reservada", "atendida", "ausente", "cancelada", "reprogramada"]
