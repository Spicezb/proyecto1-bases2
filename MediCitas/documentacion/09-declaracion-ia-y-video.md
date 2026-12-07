# 09. Video de Demostración y Declaración de Uso de IA

[← 08. Guía de Ejecución, Pruebas y Matriz](./08-guia-ejecucion-pruebas-y-matriz.md) | [Índice](../../README.md#documentación-etapa-2-plataforma-analítica-olap)

---

## 1. Video de Demostración (Etapa 2 — Máximo 10 minutos)

- **Enlace al video:** `[PENDIENTE: insertar enlace al video de demostración Etapa 2]`

### Guion de verificación cubierto en el video (Entregable #4)

1. **Recorrido real OLTP → OLAP (`CA2`):** creación/actualización de una cita en la API de MediCitas (`POST /api/appointments`), disparo del DAG `medicitas_etapa2_olap` en Airflow y reflejo inmediato del cambio en el indicador correspondiente del dashboard de Superset.
2. **Dashboard y filtros interactivos (`E2-9 / E2-10`):** navegación por los KPIs de volumen, tasa de completitud, no-show, cancelación, reprogramación y tiempos de espera, aplicando filtros cruzados por periodo, clínica, especialidad y profesional.
3. **Aislamiento por clínica (`CA7`):** inicio de sesión con `clinica_a` y `clinica_b` mostrando la restricción RLS por `clinic_id` y el bloqueo de SQL Lab y edición.
4. **Orquestación en Airflow (`E2-8`):** visualización del grafo de 6 tareas (`extract_lote` → `validate_raw` → `transform_spark` → `validate_staging` → `publish_warehouse` → `register_hive_catalog`) y logs de auditoría.
5. **Idempotencia sin duplicados (`CA3`):** re-ejecución del DAG sobre el mismo estado verificando que el conteo total en `fact_citas` y los KPIs permanecen idénticos.
6. **Recuperación ante carga interrumpida (`CA5`):** demostración del staging aislado y la publicación atómica por lote que impide lecturas parciales y permite reanudar limpiamente tras un fallo.

---

## 2. Declaración de Uso de Inteligencia Artificial (Etapa 2)

En cumplimiento de las directrices del curso, se declara de manera transparente el uso de herramientas de Inteligencia Artificial durante el desarrollo de la **Etapa 2 (Plataforma Analítica OLAP)** de **MediCitas**:

### Herramientas utilizadas
- Asistentes de programación basados en LLM integrados en el entorno de desarrollo (Antigravity / modelos Gemini y asistencia de IDE).

### Componentes en los que se utilizó apoyo de IA
- **Infraestructura y Docker:** afinamiento de `Dockerfile` multi-arquitectura (`amd64`/`arm64`) con reintentos de red para Python/Spark/Airflow/Superset y resolución de incompatibilidades de fines de línea (`LF` en scripts `.sh`).
- **Esquema de extracción y seeding SQL:** apoyo en la redacción de `16-olap-extraccion.sql` (esquema `olap_extract` con mínimo privilegio), `18-seeding-olap.sql` (generación sintética determinística sin solapamientos GiST) y `control_dataset.sql` / `control_expected.json`.
- **Pipeline PySpark y Airflow:** asistencia en la implementación modular de `extract_oltp.py`, `validate_raw.py`, `transform_spark.py` (incluyendo la lógica **SCD Tipo 2** en `dim_profesional`), `validate_staging.py`, `publish_warehouse.py` y el DAG `medicitas_olap.py`.
- **Pruebas automatizadas y documentación:** expansión de la batería de pruebas Jest (`160` casos) y Pytest (`89` casos) cubriendo `CA1`–`CA8`, así como estructuración de esta documentación técnica modular en `documentacion/`.

### Verificaciones técnicas realizadas por el equipo

Todo código, consulta SQL y configuración asistida por IA fue revisado, ejecutado y validado empíricamente por el equipo sobre el entorno real en Docker:

1. **Pruebas automatizadas completas:** ejecución y verificación de **249 pruebas pasando (0 fallos, 0 errores)**:
   - `160/160` pruebas Jest en `MediCitas/` (regresión completa de Etapa 1).
   - `89/89` pruebas Pytest dentro de `airflow-scheduler` validando `CA1`–`CA7`, SCD Tipo 2, cuarentena, idempotencia y API real de Superset.
2. **Conciliación manual (`CA6`):** contraste aritmético directo entre los cálculos esperados de `control_expected.json` y los resultados producidos por PySpark y las vistas SQL (incluyendo denominadores `NULL`, reprogramaciones `103->104` y versiones SCD2).
3. **Verificación de seguridad real (`CA7`):** pruebas directas contra PostgreSQL OLTP con `medicitas_etl_reader` (confirmando rechazo en tablas `public`) y contra Superset con `clinica_a` y `clinica_b` (confirmando RLS y respuestas HTTP `403` en SQL Lab, datasets, RLS y conexiones).
4. **Benchmark empírico (`CA8`):** ejecución real de `benchmark_ca8.py` sobre 600,000 registros sintéticos (3 corridas por variante) confirmando la mejora de rendimiento (`1.355×`) documentada en [`informe_ca8.md`](../analytics/evidencias/ca8/informe_ca8.md).

---

[← 08. Guía de Ejecución, Pruebas y Matriz](./08-guia-ejecucion-pruebas-y-matriz.md) | [Índice](../../README.md#documentación-etapa-2-plataforma-analítica-olap)
