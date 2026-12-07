# 03. Modelo Dimensional Estrella, Diccionario de Datos y SCD Tipo 2 (`E2-7`, Módulo Grupo de 3)

## 1. Modelo Estrella

El almacén analítico se implementa con tablas **Parquet** almacenadas en `/data/medicitas/warehouse/` y registradas de forma persistente en **Hive Metastore** (`default`), consultables por nombre desde Spark SQL en cualquier sesión nueva sin vistas temporales.

```mermaid
erDiagram
    DIM_CLINICA ||--o{ FACT_CITAS : clinica_sk
    DIM_PROFESIONAL ||--o{ FACT_CITAS : profesional_sk
    DIM_SERVICIO ||--o{ FACT_CITAS : servicio_sk
    DIM_FECHA ||--o{ FACT_CITAS : fecha_creacion_sk
    DIM_FECHA ||--o{ FACT_CITAS : fecha_atencion_sk

    FACT_CITAS {
        int clinic_id
        int appointment_id
        int previous_appointment_id
        bigint clinica_sk
        bigint profesional_sk
        bigint servicio_sk
        int fecha_creacion_sk
        int fecha_atencion_sk
        string status_name
        double duracion_minutos
        double anticipacion_horas
        boolean es_reprogramada
        int version
        string anio_mes "PARTICION"
    }

    DIM_PROFESIONAL {
        bigint profesional_sk PK
        int clinic_id
        int clinic_professional_id
        string professional_name
        string primary_specialty_name "SCD2"
        int version_num
        timestamp valid_from
        timestamp valid_to
        boolean is_current
        string attr_hash
    }
```

### Granularidad del Hecho (`fact_citas`)
- **Snapshot acumulativo de una cita identificada dentro de una clínica:** clave natural `(clinic_id, appointment_id)`.
- Distingue la **identidad de la cita** de las **versiones** que la actualizan (`version`): nunca existen dos filas para la misma cita por haber recibido varias versiones.
- **Particionamiento justificado:** `fact_citas` se particiona físicamente por **`anio_mes` (`YYYY-MM`)**, derivado de la fecha de atención programada en la zona horaria de la clínica. Evita particiones excesivamente pequeñas (como particionar por día) y habilita poda de particiones (*Partition Pruning*) en las consultas filtradas por periodo.

---

## 2. Diccionario de Datos y Ubicaciones Parquet

| Tabla | Ubicación Parquet | Clave Sustituta (Determinística) | Columnas principales |
| :--- | :--- | :--- | :--- |
| **`fact_citas`** | `/data/medicitas/warehouse/fact_citas/anio_mes=YYYY-MM/` | N/A (clave natural `clinic_id, appointment_id`) | `previous_appointment_id`, `clinica_sk`, `profesional_sk`, `servicio_sk`, `fecha_creacion_sk`, `fecha_atencion_sk`, `appointment_status_id`, `status_name`, `scheduled_start_at`, `scheduled_end_at`, `created_at`, `updated_at`, `duracion_minutos`, `anticipacion_horas`, `es_reprogramada`, `version`, `last_batch_id`, `anio_mes` |
| **`dim_clinica`** | `/data/medicitas/warehouse/dim_clinica/` | `clinica_sk = abs(xxhash64('clinica', clinic_id))` | `clinic_id`, `clinic_name`, `clinic_timezone`, `is_active`, `created_at`, `updated_at` |
| **`dim_servicio`** | `/data/medicitas/warehouse/dim_servicio/` | `servicio_sk = abs(xxhash64('servicio', clinic_id, clinic_service_id))` | `clinic_id`, `clinic_service_id`, `service_id`, `service_name`, `specialty_id`, `specialty_name`, `duration_minutes`, `is_active` |
| **`dim_fecha`** | `/data/medicitas/warehouse/dim_fecha/` | `fecha_sk = YYYYMMDD (INT)` | `fecha`, `anio`, `mes`, `dia`, `anio_mes`, `trimestre`, `dia_semana`, `es_fin_de_semana`. Cumple **dos roles** en `fact_citas`: fecha de creación (`fecha_creacion_sk`) y fecha de atención programada (`fecha_atencion_sk`). |
| **`dim_profesional`** *(SCD2)* | `/data/medicitas/warehouse/dim_profesional/` | `profesional_sk = abs(xxhash64('profesional', clinic_id, clinic_professional_id, version_num))` | `clinic_id`, `clinic_professional_id`, `professional_id`, `license_id`, `professional_name`, `primary_specialty_id`, `primary_specialty_name`, `is_active`, `version_num`, `valid_from`, `valid_to`, `is_current`, `attr_hash` |

### Política para dimensiones aún no disponibles
Si una cita hace referencia a una clínica, profesional o servicio que no existe en las dimensiones del lote (integridad referencial rota), **no se crea una fila huérfana ni un miembro ficticio silencioso**: la cita es rechazada y enviada a `/data/medicitas/quarantine/<batch_id>/rejected_appointments/` con su motivo (`referencia_clinica_inexistente`, `referencia_profesional_inexistente` o `referencia_servicio_inexistente`), preservando la integridad estricta del modelo estrella y permitiendo su reprocesamiento cuando la dimensión esté disponible.

---

## 3. Módulo SCD Tipo 2 en `dim_profesional` (Obligatorio para Grupo de 3)

- **Atributo descriptivo versionado:** `primary_specialty_name` (junto con `primary_specialty_id` e `is_active`), monitoreado mediante un hash SHA-256 (`attr_hash`).
- **Control de versiones e idempotencia:**
  - Si el snapshot entrante produce el mismo `attr_hash` que la versión vigente (`is_current = true`), **no se crea una nueva versión** (repetir un cambio o lote es 100% idempotente).
  - Si el `attr_hash` cambia (por ejemplo, `dra. maría rojas` pasa de `medicina general` a `cardiología`), se cierra la versión previa (`valid_to = change_ts`, `is_current = false`) y se abre la nueva versión (`version_num + 1`, `valid_from = change_ts`, `valid_to = NULL`, `is_current = true`).
  - Los intervalos `[valid_from, valid_to)` de una misma clave `(clinic_id, clinic_professional_id)` **nunca se solapan** (validado automáticamente en `validate_staging.py`).
- **Instante de negocio para asociación histórica:** **`created_at` de la cita**.
  - Las citas creadas *antes* del cambio de especialidad apuntan al `profesional_sk` de la versión 1.
  - Las citas creadas *después* apuntan al `profesional_sk` de la versión 2.
  - Cuando una cita existente cambia de estado posteriormente (ej. `reservada` $\rightarrow$ `atendida`), el ETL preserva explícitamente su `profesional_sk` original y **no la mueve arbitrariamente a la versión actual**.
- **Límite declarado de la implementación:** no se resuelven correcciones retroactivas arbitrarias de historial (re-escribir vigencias cerradas hacia atrás en el tiempo); la evolución histórica se captura hacia adelante conforme llegan los cambios en los lotes.
