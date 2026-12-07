# 08. Guía de Ejecución, Pruebas y Matriz de Cumplimiento

[← 07. Seguridad, Aislamiento y Privacidad](./07-seguridad-aislamiento-y-privacidad.md) | [Índice](../../README.md#documentación-etapa-2-plataforma-analítica-olap) | [09. Declaración de IA y Video →](./09-declaracion-ia-y-video.md)

---

## 1. Requisitos Previos y Arranque Reproducible

- **Requisitos:** Docker Desktop (Windows/macOS) o Docker Engine + Compose v2 (Linux), Node.js 18+ (para ejecutar las pruebas Jest del lado OLTP).
- **Configuración inicial de entorno:**

```bash
cd MediCitas
cp .env.example .env
```

- **Construir y levantar la plataforma completa (OLTP + OLAP — 19 servicios):**

```bash
docker compose up -d --build
```

- **Verificar estado de los contenedores:**

```bash
docker compose ps
```

### URLs principales

| Servicio | URL local | Propósito |
|---|---|---|
| API Gateway (OLTP) | `http://localhost:3000` | Endpoints REST de Etapa 1 |
| Keycloak (IAM) | `http://localhost:8080` | Autenticación y emisión de JWT |
| Apache Airflow | `http://localhost:8081` | Orquestación del DAG `medicitas_etapa2_olap` |
| Apache Superset | `http://localhost:8088` | Dashboard analítico y cuentas RLS |

---

## 2. Ejecución del Pipeline ETL (Inicial, Incremental y Reproceso)

### Carga inicial o incremental (detección automática por watermark)

```bash
docker compose exec airflow-scheduler airflow dags unpause medicitas_etapa2_olap
docker compose exec airflow-scheduler airflow dags trigger medicitas_etapa2_olap
```

### Reproceso controlado de un rango específico (CA4)

```bash
docker compose exec airflow-scheduler airflow dags trigger medicitas_etapa2_olap \
  --conf '{"mode": "reprocess", "start_date": "2026-01-01T00:00:00Z", "end_date": "2026-04-30T23:59:59Z"}'
```

### Limpieza de entorno (reinicio limpio incluyendo volúmenes)

```bash
docker compose down -v
```

### Etiqueta Git de línea base de Etapa 1

El último commit de Etapa 1 en el historial es `dc8ac6e` (`Declaracion del uso de IA`). Para crear/verificar la etiqueta de referencia:

```bash
git tag -a v1.0-etapa1-oltp dc8ac6e -m "Cierre de Etapa 1 (OLTP) antes de cambios de Etapa 2 (OLAP)"
git tag -l
```

---

## 3. Conjuntos de Datos Reproducibles

La solución incluye tres conjuntos de datos determinísticos versionados en el repositorio:

| Conjunto | Archivo | Semilla / Tamaño | Propósito |
|---|---|---|---|
| **Dataset OLTP operativo/analítico** | [`MediCitas/transactional/BD/18-seeding-olap.sql`](../transactional/BD/18-seeding-olap.sql) | `setseed(0.2026)` — **9,546 citas** en 15 meses (`2025-11` a `2027-01`), 3 clínicas, 5 estados, **737 reprogramaciones reales** (`previousappointmentid`), 0 solapamientos GiST | Poblar dashboards realistas con variedad y volumen representativo. |
| **Dataset de control (CA6)** | [`MediCitas/analytics/datasets/control_dataset.sql`](../analytics/datasets/control_dataset.sql) y [`control_expected.json`](../analytics/datasets/control_expected.json) | Determinístico — 3 clínicas, 3 especialidades, 4 profesionales, 3 meses + mes vacío (`2026-09`), 5 estados, reprogramación (`103->104`), duplicado (`201`), versión atrasada (`v1` vs `v2`), 2 filas inválidas (`901`, `902`), cambio SCD2 y denominadores `NULL` | Conciliación exacta 100% entre cálculos manuales y salida de `fact_citas` / vistas. |
| **Dataset de benchmark (CA8)** | [`MediCitas/analytics/jobs/benchmark_ca8.py`](../analytics/jobs/benchmark_ca8.py) | `seed = 2026` — **600,000 filas** distribuidas en 12 meses y 3 clínicas | Comparación controlada de optimización física (sin partición vs. particionado por `year_month` + `clinic_id`). |

---

## 4. Suite de Pruebas Automatizadas (249 Pruebas Totales)

### A. Pruebas OLTP / Microservicios — Jest (`160/160` pasando)

Desde la carpeta `MediCitas/`:

```bash
npm test
```

Incluye **13 suites** (pruebas unitarias con sus respectivos runners formateados `.js` + pruebas de integración):
- Autenticación, citas/agenda, servicios/profesionales, pacientes, notas clínicas / mi-agenda, auditoría/roles y flujos de integración.

### B. Pruebas Analíticas OLAP — Pytest (`89/89` pasando)

Desde la carpeta `MediCitas/` (con los contenedores arriba):

```bash
docker compose exec airflow-scheduler pytest /opt/airflow/tests
```

| Archivo de prueba | Casos | Cobertura principal |
|---|---:|---|
| `test_common_y_config.py` | 22 | Configuración `etl_config.json`, utilidades de batch/watermark, lectura/escritura segura |
| `test_schemas_y_normalizacion.py` | 16 | Esquemas PySpark, normalización de estados/fechas, ausencia de PII |
| `test_validaciones_etl_avanzadas.py` | 18 | Deduplicación, resolución por `version`, cuarentena de inválidos, publicación atómica |
| `test_ca6_conciliacion_control.py` | 12 | Conciliación exacta contra `control_expected.json`, SCD Tipo 2 y denominadores `NULL` |
| `test_ca1_persistencia_catalogo.py` | 7 | Persistencia en volumen, Hive Metastore, Spark Thrift Server y catálogo Hive (`default`) |
| `test_ca7_aislamiento_superset.py` | 6 | Login real de `clinica_a`/`clinica_b`, RLS por `clinic_id`, bloqueo `403` en SQL Lab y edición |
| `test_airflow_dag_structure.py` | 7 | Estructura de 6 tareas, dependencias, `max_active_runs=1` y configuración del DAG |
| `test_ca2_recorrido_real_api.py` | 1 | Flujo E2E completo: creación de cita vía API OLTP → DAG Airflow → verificación en Superset/Warehouse |

---

## 5. Resumen del Experimento de Optimización (CA8)

Para ejecutar el benchmark reproducible de optimización física:

```bash
docker compose exec airflow-scheduler python /opt/airflow/jobs/benchmark_ca8.py
```

- **Dataset:** 600,000 filas sintéticas (`seed=2026`), 3 corridas por variante.
- **Variante base:** Parquet sin particionar (`fact_cita_base`).
- **Variante optimizada:** Parquet particionado por `(year_month, clinic_id)` con *partition pruning* (`fact_cita_opt`).
- **Resultado medido:** aceleración global de **`1.355×`** en consultas analíticas filtradas por periodo y clínica, con reducción significativa en volumen de archivos escaneados.
- **Informe completo y evidencia:** [`MediCitas/analytics/evidencias/ca8/informe_ca8.md`](../analytics/evidencias/ca8/informe_ca8.md).
- **Optimización complementaria de consulta SQL:** [`MediCitas/analytics/queries/optimizacion.md`](../analytics/queries/optimizacion.md) (agregación sobre `fact_citas` previa a los `BroadcastHashJoin` con dimensiones sobre 5,200 filas: **20.37%** de mejora promedio, de `0.5233s` a `0.4167s`).

---

## 6. Matriz de Cumplimiento: Requisito – Criterio – Prueba – Evidencia

| Requisito | Descripción | Criterio | Prueba(s) automatizada(s) | Evidencia / Artefacto |
|---|---|---|---|---|
| **E2-1** | Plataforma analítica persistente en Docker (Hive Metastore, Spark Thrift, Airflow, Superset) | **CA1** | `test_ca1_persistencia_catalogo.py` | `MediCitas/docker-compose.yml`, `hive_catalog.py` |
| **E2-2** | Extracción incremental con corte determinístico (`updated_at`, `appointment_id`) y lote auditable | **CA2, CA3** | `test_common_y_config.py`, `test_ca2_recorrido_real_api.py` | `MediCitas/transactional/BD/16-olap-extraccion.sql`, `extract_oltp.py` |
| **E2-3** | Modelo dimensional en estrella (`fact_citas` + 4 dimensiones) | **CA1, CA6** | `test_schemas_y_normalizacion.py`, `test_ca6_conciliacion_control.py` | `transform_spark.py`, `MediCitas/documentacion/03-modelo-dimensional-y-scd2.md` |
| **E2-4** | **SCD Tipo 2** en `dim_profesional` (obligatorio para grupo de 3) | **CA5, CA6** | `test_ca5_scd2_profesional.py`, `test_ca6_conciliacion_control.py`, `test_validaciones_etl_avanzadas.py` | `transform_spark.py` (`profesional_sk`, `valid_from`, `valid_to`, `is_current`, `attr_hash`) |
| **E2-5** | ETL en PySpark: limpieza, deduplicación, versión vigente y cuarentena | **CA3, CA5, CA6** | `test_ca5_cuarentena.py`, `test_ca5_version_atrasada.py`, `test_validaciones_etl_avanzadas.py`, `test_schemas_y_normalizacion.py` | `validate_raw.py`, `transform_spark.py`, `validate_staging.py` |
| **E2-6** | Publicación atómica / idempotente sin lecturas parciales y recuperación ante fallos | **CA3, CA4** | `test_idempotencia_integracion.py`, `test_ca4_recuperacion_extraccion.py`, `test_ca4_recuperacion_transformacion.py`, `test_ca4_recuperacion_publicacion.py`, `test_concurrencia_publicacion_real.py` | `publish_warehouse.py`, `_manifest.json` |
| **E2-7** | Reproceso controlado de rangos históricos sin duplicados | **CA3, CA4** | `test_validaciones_etl_avanzadas.py`, `test_idempotencia_integracion.py` | `medicitas_olap.py`, `extract_oltp.py` |
| **E2-8** | Orquestación en Apache Airflow (6 tareas, reintentos, sin solapamiento) | **CA2, CA4** | `test_airflow_dag_structure.py` | `MediCitas/analytics/dags/medicitas_olap.py` |
| **E2-9** | Indicadores exactos (tasas, reprogramación, tiempos de espera) y denominadores `NULL` | **CA6** | `test_ca6_conciliacion_control.py` | `MediCitas/analytics/queries/*.sql`, `control_expected.json` |
| **E2-10** | Dashboard en Apache Superset conectado por Spark Thrift con filtros interactivos y exportable | **CA2, CA7** | `test_ca2_recorrido_real_api.py`, `test_ca7_aislamiento_superset.py` | `MediCitas/analytics/superset/exports/medicitas_dashboard.zip`, `bootstrap_superset.py` |
| **E2-11** | Seguridad, mínimo privilegio OLTP, ausencia de PII y aislamiento RLS en Superset | **CA7** | `test_ca7_aislamiento_superset.py`, `test_schemas_y_normalizacion.py` | `16-olap-extraccion.sql`, `17-olap-usuario.sh`, `bootstrap_superset.py` |
| **E2-12** | Optimización física medible y evidencia empírica reproducible | **CA8** | `benchmark_ca8.py` | `MediCitas/analytics/evidencias/ca8/informe_ca8.md` (`1.355×`) |

---

[← 07. Seguridad, Aislamiento y Privacidad](./07-seguridad-aislamiento-y-privacidad.md) | [Índice](../../README.md#documentación-etapa-2-plataforma-analítica-olap) | [09. Declaración de IA y Video →](./09-declaracion-ia-y-video.md)
