# 02. Extracción por Lotes, Corte Incremental y Lotes Recuperables (`E2-1` a `E2-4`)

## 1. Cambios mínimos y retrocompatibles en el OLTP (`E2-1`)

Para soportar detección de cambios sin borrado físico y sin afectar las 160 pruebas de la Etapa 1, se realizaron únicamente 4 adiciones al OLTP:

1. **Columna `version INT NOT NULL DEFAULT 1 CHECK (version >= 1)`** en `appointments` ([01-creacion.sql](../transactional/BD/01-creacion.sql)): versión monotónica incrementada atómicamente (`version = version + 1, updatedat = now()`) dentro de la misma transacción de negocio en `reprogramarcita` y `cambiarestadocita` ([04-citasAgendaSP.sql](../transactional/BD/04-citasAgendaSP.sql)).
2. **Columna `previousappointmentid INT REFERENCES appointments(appointmentid)`** en `appointments`: cuando `reprogramarcita` marca la cita original como `reprogramada` (estado `5`) e inserta la nueva cita, almacena el ID de la cita anterior para conciliar ambas identidades en el warehouse (`E2-8`).
3. **Índice compuesto `idx_appointments_olap_watermark ON appointments (updatedat, appointmentid)`**: acelera la lectura incremental por marca de agua sin escaneos completos.
4. **Esquema `olap_extract` y usuario `medicitas_etl_reader`** ([16-olap-extraccion.sql](../transactional/BD/16-olap-extraccion.sql), [17-olap-usuario.sh](../transactional/BD/17-olap-usuario.sh)): expone exclusivamente columnas analíticas no-PII a través de 4 funciones `SECURITY DEFINER`.

---

## 2. Esquema de Extracción (`analytics/config/etl_config.json`)

Toda la configuración del extractor es declarativa en [etl_config.json](../analytics/config/etl_config.json):

| Entidad | Función OLTP | Archivo crudo | Columnas extraídas (cero PII) |
| :--- | :--- | :--- | :--- |
| **Citas** | `olap_extract.extraer_citas(last_ts, last_id, upper_bound)` | `appointments.jsonl` | `clinic_id`, `appointment_id`, `previous_appointment_id`, `clinic_professional_id`, `clinic_service_id`, `appointment_status_id`, `status_name`, `scheduled_start_at`, `scheduled_end_at`, `created_at`, `updated_at`, `version`, `is_blocked`, `clinic_timezone` |
| **Clínicas** | `olap_extract.extraer_clinicas()` | `clinics.jsonl` | `clinic_id`, `clinic_name`, `clinic_timezone`, `is_active`, `created_at`, `updated_at` |
| **Profesionales** | `olap_extract.extraer_profesionales()` | `professionals.jsonl` | `clinic_id`, `clinic_professional_id`, `professional_id`, `license_id`, `professional_name`, `primary_specialty_id`, `primary_specialty_name`, `is_active`, `created_at`, `updated_at` |
| **Servicios** | `olap_extract.extraer_servicios()` | `services.jsonl` | `clinic_id`, `clinic_service_id`, `service_id`, `service_name`, `specialty_id`, `specialty_name`, `duration_minutes`, `is_active`, `created_at`, `updated_at` |

---

## 3. Estrategia de Selección Incremental, Empates y Concurrencia (`E2-2`, `E2-4`)

### ¿Por qué no basta `MAX(appointment_id)`?
Porque una cancelación, un desenlace (`atendida`/`ausente`) o una reprogramación modifican filas existentes cuyo `appointment_id` ya fue extraído en un lote anterior.

### Estrategia implementada en [extract_oltp.py](../analytics/jobs/extract_oltp.py)
1. **Snapshot consistente:** toda la extracción (citas + 3 dimensiones) corre dentro de una única transacción `ISOLATION LEVEL REPEATABLE READ READ ONLY`.
2. **Watermark compuesto `(updated_at, appointment_id)`:**
   ```sql
   WHERE (
       p_last_updated_at IS NULL
       OR a.updatedat > p_last_updated_at
       OR (a.updatedat = p_last_updated_at AND a.appointmentid > COALESCE(p_last_appointment_id, 0))
   )
   AND (p_upper_bound IS NULL OR a.updatedat <= p_upper_bound)
   ORDER BY a.updatedat ASC, a.appointmentid ASC
   ```
   Si dos citas comparten exactamente el mismo microsegundo en `updatedat`, el desempate por `appointmentid` evita huecos y pérdidas.
3. **Límite superior seguro (`upper_bound`):** por defecto se aplica `NOW() - make_interval(secs => 2)` (`safety_lag_seconds = 2`, configurable). Así, una transacción concurrente en vuelo que inició antes del corte y confirma milisegundos después queda cubierta limpiamente en el siguiente lote.
4. **Corte entre carga inicial e incremental (`E2-4`):**
   - `--mode initial`: extrae todo el historial hasta `upper_bound` y persiste ese punto de corte en `extract_checkpoint.json`.
   - `--mode incremental`: arranca estrictamente desde `(last_updated_at, last_appointment_id)` hasta el nuevo `upper_bound`.
   - `--mode reprocess --start-date ... --end-date ...`: reextrae una ventana histórica sin alterar ni retroceder `extract_checkpoint.json`.
   - Si por relectura o solapamiento un registro aparece en dos lotes, la deduplicación por `(clinic_id, appointment_id)` y `version` en PySpark garantiza idempotencia total.

---

## 4. Lotes Recuperables y Separación Extracción vs. Carga (`E2-3`, `CA4`)

1. **Escritura en carpeta temporal `raw/<batch_id>._tmp/`:** ningún archivo a medio escribir se considera un lote listo.
2. **Manifiesto explícito (`manifest.json`):** registra `batch_id`, `mode`, `status: "READY"`, `schema_version`, `extracted_at`, `window` (`lower`, `upper_bound`, `max_watermark`), `row_counts`, `files` y `schemas`.
3. **Publicación atómica del lote crudo:** solo al finalizar y sincronizar a disco (`fsync`) todos los `.jsonl` y el `manifest.json`, se renombra `._tmp` $\rightarrow$ `<batch_id>` con `os.replace`.
4. **Avance seguro del punto de control:** `control/extract_checkpoint.json` **solo se actualiza después** de persistir el lote completo (mediante escritura atómica con archivo temporal + `os.replace`).
5. **Estado independiente de aplicación al warehouse:** `control/load_state.json` registra cada lote como `EXTRACTED` y solo pasa a `APPLIED` tras publicarse en `warehouse/`, permitiendo reintentar lotes pendientes sin perder ni duplicar extracciones.
6. **Recuperación ante fallas (`CA4`):** si una extracción se interrumpe a mitad de escritura (`--simulate-crash-mid-write`), el directorio `._tmp` es rechazado por [validate_raw.py](../analytics/jobs/validate_raw.py), `extract_checkpoint.json` no avanza, y el siguiente intento limpia huérfanos `._tmp` y reextrae sin pérdida silenciosa.
