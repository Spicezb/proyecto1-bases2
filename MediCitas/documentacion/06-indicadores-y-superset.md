# 06. Indicadores Analíticos (Spark SQL) y Dashboard en Apache Superset (`E2-9`)

## 1. Los Cuatro Indicadores Oficiales

Todos los indicadores se ejecutan mediante **Spark SQL** sobre las tablas Parquet catalogadas en Hive Metastore (expuestas vía **Spark Thrift Server** en el puerto `10000`, nunca sobre el OLTP ni sobre metadatos PostgreSQL). Todos admiten filtrado por **clínica**, **periodo de atención programada (`anio_mes` / `fecha_atencion`)** y desgloses por **profesional** o **servicio**.

| # | Vista Spark SQL | Archivo fuente | Fórmula de negocio | Manejo de casos especiales |
| :---: | :--- | :--- | :--- | :--- |
| **a)** | `vw_citas_estado` | [citas_estado.sql](../analytics/queries/citas_estado.sql) | `COUNT(*)` agrupado por clínica, fecha/mes de atención, `estado`, profesional y servicio | Muestra `reprogramada` como estado independiente, sin mezclarlo con `cancelada`. |
| **b)** | `vw_tasa_ausentismo` | [tasa_ausentismo.sql](../analytics/queries/tasa_ausentismo.sql) | `100.0 * ausentes / (atendidas + ausentes)` | Si `atendidas + ausentes = 0`, retorna `CAST(NULL AS DOUBLE)` (sin datos, nunca `0` engañoso). |
| **c)** | `vw_tasa_cancelacion` | [tasa_cancelacion.sql](../analytics/queries/tasa_cancelacion.sql) | `100.0 * canceladas / (reservadas + atendidas + ausentes + canceladas)` | **Excluye** los registros cuyo estado final es `reprogramada`. Si el denominador es `0`, retorna `NULL`. |
| **d)** | `vw_anticipacion_promedio` | [anticipacion_promedio.sql](../analytics/queries/anticipacion_promedio.sql) | `AVG(anticipacion_horas)` donde `anticipacion_horas = (scheduled_start_at - created_at) / 3600` | Filtra `status_name <> 'reprogramada' AND es_reprogramada = false`. Una nueva cita originada por reprogramación usa su **propia** `created_at`. |

### Limitaciones documentadas de los indicadores
- **No tiempo real:** la capa analítica refleja el estado hasta el último lote completado (`load_state.json -> last_applied_at`).
- **Sin tasa de ocupación de agenda:** excluida por alcance, ya que requiere un modelo separado de capacidad instalada por horario y bloqueos.
- **Tasa de ausentismo en periodos futuros:** en meses con citas únicamente `reservada` (aún no ocurridas), el denominador es `0` y el indicador devuelve correctamente `NULL`.

---

## 2. Automatización y Caché en Apache Superset (`E2-9`, `E2-11`)

La inicialización completa de Superset ocurre de forma desatendida en `superset-init` mediante [bootstrap_superset.py](../analytics/superset/bootstrap_superset.py) y [superset_config.py](../analytics/superset/superset_config.py):

1. Espera a que Spark Thrift Server esté saludable y que las 5 tablas estrella existan en Hive Metastore.
2. Crea/actualiza la conexión `MediCitas Spark SQL` (`hive://spark-thrift:10000/default`) y las 4 vistas analíticas (`vw_citas_estado`, `vw_tasa_ausentismo`, `vw_tasa_cancelacion`, `vw_anticipacion_promedio`).
3. Importa automáticamente el dashboard completo desde [medicitas_dashboard.zip](../analytics/superset/exports/medicitas_dashboard.zip) con los 4 indicadores, títulos, unidades, filtros de periodo y desgloses por profesional y servicio.
4. Crea los roles por clínica (`Clinica_A`, `Clinica_B`), los usuarios restringidos (`clinica_a`, `clinica_b`) y todas las reglas **RLS** sobre las tablas y vistas expuestas.
5. **Política de caché y consistencia:**
   - Tras publicar un nuevo lote, las consultas reflejan los datos actualizados al refrescar (o forzar recarga sin caché obsoleta).
   - Durante una publicación o recuperación (`publishing.lock` activo), las consultas analíticas quedan bloqueadas para no servir resultados parciales ni desde Superset ni desde su caché.
   - Al reiniciar `superset`, `hive-metastore` y `spark-thrift`, toda la configuración, dashboards, roles y reglas RLS persisten intactas (`metastore_db` + `superset_db` en `postgres-analytics`, verificado por `CA1`).
