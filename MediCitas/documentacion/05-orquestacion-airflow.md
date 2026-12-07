# 05. Orquestación del Pipeline con Apache Airflow (`E2-6`)

## 1. DAG Principal: `medicitas_etapa2_olap`

Definido en [analytics/dags/medicitas_olap.py](../analytics/dags/medicitas_olap.py) y ejecutado por `airflow-scheduler` (`LocalExecutor`) con metadatos persistidos en `postgres-analytics` (`airflow_db`).

### Grafo de Tareas y Dependencias

```text
[1. extract_lote]
       │
       ▼
[2. validate_raw]
       │
       ▼
[3. transform_spark]
       │
       ▼
[4. validate_staging]
       │
       ▼
[5. publish_warehouse]
       │
       ▼
[6. register_hive_catalog]
```

| Tarea | Script / Función | Responsabilidad |
| :--- | :--- | :--- |
| `extract_lote` | `_extract_lote` $\rightarrow$ `extract_oltp.py` | Determina el modo (`initial`, `incremental` o `reprocess`), genera un `batch_id` determinístico por `run_id`, extrae del OLTP y comparte `batch_id` vía XCom. |
| `validate_raw` | `validate_raw.py` | Verifica integridad, estado `READY`, columnas y conteos del lote en `raw/`. |
| `transform_spark` | `transform_spark.py` | Ejecuta PySpark: dimensiones, SCD Tipo 2, cuarentena, deduplicación y reconstrucción por particiones hacia `staging/`. |
| `validate_staging` | `validate_staging.py` | Valida unicidad, no-nulos, FKs e invariantes SCD Tipo 2 antes de publicar. |
| `publish_warehouse` | `publish_warehouse.py` | Publica dimensiones y particiones afectadas en `warehouse/` con lock, registro y recuperación automática (`--recover`) en reintentos. |
| `register_hive_catalog` | `register_hive_catalog.py` | Garantiza que las 5 tablas y particiones estén sincronizadas y consultables en Hive Metastore. |

---

## 2. Control de Concurrencia, Reintentos y Fallas

- **Prevención de ejecuciones solapadas:** `max_active_runs=1` y `catchup=False`. Ninguna corrida nueva puede corromper una publicación o extracción en curso.
- **Reintentos seguros e idempotentes:**
  - `extract_lote` deriva `batch_id = f"batch_etl_{sha256(run_id)[:16]}"`. Si un task falla y Airflow lo reintenta, reutiliza el mismo `batch_id` sin crear lotes duplicados.
  - Si `publish_warehouse` falla tras publicar parte de las particiones, en el reintento detecta `publishing.lock` / `publish_registry.json` y se invoca automáticamente con `--recover --action resume`.
- **Propagación de errores:** cada job corre como subproceso aislado y valida `returncode == 0`. Si una tarea falla, Airflow la marca `FAILED` y las dependientes quedan en `upstream_failed` (nunca aparentan éxito).
- **Métricas y trazabilidad por corrida:** cada tarea imprime en los logs de Airflow las cantidades leídas, válidas, rechazadas, particiones afectadas, versiones SCD2, tiempos de ejecución y estado final, además de quedar persistidas en `manifest.json`, `staging_manifest.json` y `load_state.json`.

---

## 3. Parametrización y Reprocesamiento sin Editar Código

El DAG admite ejecución programada y ejecución manual con parámetros vía `dag_run.conf`:

```bash
# Carga automática (initial si no hay checkpoint; incremental si ya existe)
docker compose exec airflow-scheduler airflow dags trigger medicitas_etapa2_olap

# Carga incremental explícita
docker compose exec airflow-scheduler airflow dags trigger medicitas_etapa2_olap \
  --conf '{"mode": "incremental"}'

# Reprocesamiento de un periodo específico sin tocar código
docker compose exec airflow-scheduler airflow dags trigger medicitas_etapa2_olap \
  --conf '{"mode": "reprocess", "start_date": "2026-10-01T00:00:00+00:00", "end_date": "2026-11-01T00:00:00+00:00"}'
```
