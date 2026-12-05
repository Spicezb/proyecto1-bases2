# MediCitas — Avance 1 de Etapa 2 (Airflow + ETL)

## Alcance
Se agregan/modifican únicamente archivos para la parte de orquestación y endurecimiento de extracción:

- **Nuevo:** `analytics/dags/medicitas_olap.py`
- **Modificado:** `analytics/jobs/extract_oltp.py`
- **Modificado:** `analytics/jobs/validate_raw.py`
- **Nuevos:** `analytics/tests/test_validate_raw.py`, `analytics/tests/test_airflow_dag_structure.py`

No se cambian los servicios ni la configuración que corresponden a Xavier (Hive, Thrift, Superset).

## Qué mejora

1. DAG con cinco tareas independientes: `extract_lote >> validate_raw >> transform_spark >> validate_staging >> publish_warehouse`.
2. Lote único por DAG run, transmitido entre tareas mediante XCom. El ID es determinístico por ejecución para evitar generar otro lote por un retry.
3. Primera ejecución automática en modo `initial` si no existe checkpoint; luego `incremental`. Se admite `reprocess` con `dag_run.conf`.
4. `max_active_runs=1`, reintentos y logs por tarea. Si una tarea falla, no se publican datos nuevos como si el lote hubiera sido válido.
5. Cuando `publish_warehouse` reintenta y encuentra un lock **del mismo lote**, emplea `--recover`. Un lock de otro lote se considera error y no se sobrescribe.
6. La extracción valida el lote crudo **antes** de avanzar el checkpoint; las validaciones comprueban todas las líneas y que no falten entidades en el manifiesto.

## Instalación — PowerShell desde la raíz de MediCitas

1. Guardar o extraer este ZIP en la carpeta raíz de MediCitas, conservando `analytics/...`.
2. Ejecutar:

```powershell
docker compose --env-file .env up -d --build

docker compose --env-file .env ps

docker compose --env-file .env exec airflow-scheduler airflow dags list
```

3. En la interfaz de Airflow (puerto `AIRFLOW_PORT`, normalmente `http://localhost:8081`) buscar el DAG `medicitas_etapa2_olap`, **activarlo** (se instala pausado para evitar ejecuciones accidentales) y ejecutarlo manualmente. La primera corrida utiliza `initial` si no hay checkpoint.
4. También se puede disparar desde CLI:

```powershell
docker compose --env-file .env exec airflow-scheduler airflow dags unpause medicitas_etapa2_olap
docker compose --env-file .env exec airflow-scheduler airflow dags trigger medicitas_etapa2_olap
```

5. Revisar tareas y logs. Confirmar la presencia de carpetas de lote `raw/`, `staging/` y archivos en `warehouse/` dentro del volumen persistente.
6. Para ejecutar solo las pruebas locales sin Docker, instalar `pytest` en el entorno de Python y, desde la raíz del proyecto:

```powershell
python -m pytest -q analytics/tests/
```

En el entorno de preparación del parche se ejecutaron 7 pruebas correctamente. **No se probó Docker, PostgreSQL ni Spark reales.**

## Configuración manual del DAG

- `{}` -> `initial` si no hay checkpoint; de lo contrario `incremental`.
- `{"mode":"incremental"}` -> extracción incremental explícita.
- `{"mode":"reprocess", "start_date":"2026-11-01T00:00:00+00:00", "end_date":"2026-12-01T00:00:00+00:00"}` -> reprocesamiento de ventana, sin adelantar checkpoint de extracción.

## Pendientes críticos, parte de Andrés

- **Corte seguro:** la marca `updated_at` y la ventana de seguridad actual de 2 segundos no constituyen garantía suficiente ante commits arbitrariamente tardíos. Diseñar y probar un protocolo de corte seguro, según las alternativas permitidas por E2-2 (por ejemplo, pausa corta de escrituras con corte consistente), antes de afirmar que nunca se pierden deltas.
- **Publicación recuperable:** existe `publishing.lock` como archivo de control, pero los consumidores de Spark SQL/Superset deben respetar una barrera real para no consultar particiones parciales. Esta integración requiere coordinación con Xavier.
- **SCD2 y deduplicación:** pruebas con cambios de especialidad, versión vieja, repetición de lotes y cambio de partición.
- **Regresión E1:** comprobar las pruebas esenciales de reservas concurrentes, autenticación y RLS.

## Política de seguridad
No ejecutar `docker compose down -v` en una instalación que conserve datos: elimina volúmenes. No guardar credenciales reales en Git.
