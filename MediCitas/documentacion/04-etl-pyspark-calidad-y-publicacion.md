# 04. Transformaciones PySpark, Calidad, Cuarentena y Publicación Recuperable (`E2-5`, `E2-8`)

## 1. Procesamiento en PySpark Puro ([transform_spark.py](../analytics/jobs/transform_spark.py))

Todo el trabajo de transformación se ejecuta en **PySpark 3.5.3** (`local[*]`) sin delegar el procesamiento a `pandas` ni a bucles Python sobre registros:

1. **Esquemas explícitos ([schemas.py](../analytics/jobs/schemas.py)):**
   - Todos los archivos `.jsonl` se leen con `StructType` explícito (`RAW_APPOINTMENTS_SCHEMA`, `RAW_CLINICS_SCHEMA`, `RAW_PROFESSIONALS_SCHEMA`, `RAW_SERVICES_SCHEMA`), nunca con `inferSchema=True`.
   - Las fechas crudas se leen como `StringType` y se convierten con `to_timestamp`, evitando que una fecha malformada corrompa la fila completa y permitiendo enviarla intacta a cuarentena.
2. **Normalización temporal y de zonas horarias:**
   - La sesión Spark fija `spark.sql.session.timeZone = UTC`.
   - `normalize_timezone_col` normaliza zonas como `america/costa_rica` $\rightarrow$ `America/Costa_Rica` (respaldado por expresiones nativas Catalyst sin UDFs Python).
   - Se calculan `fecha_creacion_sk` (`YYYYMMDD`), `fecha_atencion_sk` (`YYYYMMDD`), `anio_mes` (`YYYY-MM` en hora local de la clínica), `duracion_minutos` y `anticipacion_horas`.
3. **Validación de calidad y Cuarentena (`quarantine/`):**
   - Cada cita es evaluada en PySpark contra 15 reglas de calidad: campos obligatorios no nulos, `version >= 1`, `scheduled_end_at > scheduled_start_at`, `status_name` en `{'reservada','atendida','ausente','cancelada','reprogramada'}` e integridad referencial contra `dim_clinica`, `dim_profesional` y `dim_servicio`.
   - Todo registro que falle se conserva en `/data/medicitas/quarantine/<batch_id>/rejected_appointments/` (Parquet) con sus campos originales, `rejection_reason` (lista concatenada de todos los motivos), `batch_id` y `rejected_at`.
4. **Deduplicación intra-lote e inter-ejecuciones + Control de Versiones:**
   - **Intra-lote:** `row_number() OVER (PARTITION BY clinic_id, appointment_id ORDER BY version DESC, updated_at DESC) == 1`.
   - **Inter-ejecuciones (solo particiones afectadas):** identifica las particiones `anio_mes` presentes en el lote (y la partición anterior si una cita existente cambió de mes), lee **únicamente** esas particiones desde `warehouse/fact_citas/`, preserva el `profesional_sk` histórico para citas ya existentes, une previo + entrante y aplica la misma Window Function por `version DESC, updated_at DESC, source_priority ASC`.
   - **Garantías demostradas:** repetir un lote no agrega duplicados (`CA3`); una versión atrasada (`version = 1`) nunca revierte una versión más reciente (`version = 2`, `CA5`); y las citas ajenas al lote dentro de la partición se conservan intactas.

---

## 2. Validación de `staging/` antes de Publicar ([validate_staging.py](../analytics/jobs/validate_staging.py))

Como Hive Metastore no impone restricciones de unicidad ni llaves foráneas sobre archivos Parquet, `validate_staging.py` actúa como compuerta obligatoria antes de tocar `warehouse/`:
- Verifica existencia y estado `STAGED` de `staging_manifest.json` y de las 4 dimensiones.
- Verifica unicidad de `(clinic_id, appointment_id)` en `fact_citas` (0 duplicados).
- Verifica 0 nulos en todas las columnas obligatorias y claves sustitutas.
- Verifica integridad referencial (`left_anti` joins) contra `dim_clinica`, `dim_profesional`, `dim_servicio` y `dim_fecha` (en ambos roles: creación y atención).
- Verifica invariantes **SCD Tipo 2** en `dim_profesional`: `profesional_sk` único, exactamente una fila `is_current = true` por profesional y **0 solapes** de vigencia `[valid_from, valid_to)`.

Si alguna regla falla, marca `validation_status: "FAILED"` y aborta con código `1` sin modificar `warehouse/`.

---

## 3. Protocolo de Publicación Recuperable por Particiones ([publish_warehouse.py](../analytics/jobs/publish_warehouse.py))

Sobrescribir directorios Parquet directamente no garantiza atomicidad entre varias particiones. Por ello, se implementó un protocolo recuperable en 5 fases:

1. **Bloqueo de consultas (`control/publishing.lock`):** al iniciar la publicación, se crea `publishing.lock` (`queries_blocked: true`). Cualquier intento concurrente de otro lote es rechazado mientras el lock esté activo.
2. **Registro de particiones (`control/publish_registry.json`):** anota todas las dimensiones y cada partición `anio_mes` afectada en estado `PENDING`.
3. **Respaldo + Sustitución segura:** para cada partición afectada, respalda la versión previa en `control/_publish_backup/<batch_id>/`, copia la nueva desde `staging/` a `._incoming`, realiza el swap mediante `os.replace` y actualiza esa partición a `COMMITTED` en `publish_registry.json`. **Las particiones no afectadas nunca se tocan.**
4. **Sincronización con Hive Metastore:** ejecuta `sync_warehouse_catalog(warehouse_dir)` (`hive_catalog.py`) para registrar/reparar las particiones en Hive **antes** de liberar el lock.
5. **Cierre y liberación:** marca el lote como `APPLIED` en `load_state.json`, marca `publish_registry.json` como `COMPLETED`, elimina el respaldo temporal y libera `publishing.lock`.

### Recuperación ante fallas (`CA4`)
Si la publicación se interrumpe a mitad de camino (`--simulate-crash-mid-publish`):
- `publishing.lock` **permanece activo** (no se sirven resultados parciales).
- `publish_registry.json` conserva con exactitud qué particiones quedaron `COMMITTED` y cuáles siguen `PENDING`.
- **Reanudar (`--recover --action resume`):** completa únicamente las particiones `PENDING`, sincroniza Hive y libera el lock.
- **Revertir (`--recover --action rollback`):** restaura desde `_publish_backup/<batch_id>/` todas las particiones que habían pasado a `COMMITTED`, devolviendo el warehouse a su estado anterior consistente antes de liberar el lock.
