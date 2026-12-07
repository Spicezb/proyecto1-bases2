# MediCitas — Plataforma Multi-Clínica (OLTP + OLAP)

> **Índice General de Documentación Técnica**  
> Toda la documentación del proyecto (**Etapa 1 — Sistema OLTP** y **Etapa 2 — Plataforma Analítica OLAP**) se encuentra organizada en la carpeta [`MediCitas/documentacion/`](./MediCitas/documentacion/).

---

## Documentación Etapa 1 (Sistema OLTP)

| # | Documento | Qué contiene |
|---:|---|---|
| E1-01 | [`e1-01-arquitectura-estructura-y-bd.md`](./MediCitas/documentacion/e1-01-arquitectura-estructura-y-bd.md) | Visión general del sistema, arquitectura de microservicios y flujo de comunicación, jerarquía de carpetas y diseño completo de PostgreSQL 17 (ERD, cero SQL directo, GIST/EXCLUDE, RLS multi-tenant, 4 roles de mínimo privilegio, catálogo de SPs y auditoría inmutable). |
| E1-02 | [`e1-02-seguridad-permisos-y-redis.md`](./MediCitas/documentacion/e1-02-seguridad-permisos-y-redis.md) | Seguridad e identidad con Keycloak (JWT RS256/JWKS, `obtenercontextousuario`, roles de plataforma vs clínica), matriz de permisos con extensiones justificadas y arquitectura de caché L2 en Redis 7 (invalidación quirúrgica y fail-safe). |
| E1-03 | [`e1-03-endpoints-errores-y-decisiones.md`](./MediCitas/documentacion/e1-03-endpoints-errores-y-decisiones.md) | Catálogo completo de rutas del API Gateway (Nginx) y los 4 microservicios (`admin-plataforma`, `admin-clinica`, `recepcion`, `profesional`), estándar global de respuestas/errores y justificación de decisiones tecnológicas. |
| E1-04 | [`e1-04-despliegue-pruebas-ia-y-autores.md`](./MediCitas/documentacion/e1-04-despliegue-pruebas-ia-y-autores.md) | Guía de despliegue y configuración inicial, video demostrativo y suite de pruebas de Etapa 1, declaración de uso de IA (Etapa 1) y autores/créditos del proyecto. |

---

## Documentación Etapa 2 (Plataforma Analítica OLAP)

| # | Documento | Qué contiene |
|---:|---|---|
| 01 | [`01-arquitectura-y-entorno.md`](./MediCitas/documentacion/01-arquitectura-y-entorno.md) | Arquitectura OLTP → OLAP, topología de los 19 contenedores Docker, volúmenes persistentes, Hive Metastore y Spark Thrift Server. |
| 02 | [`02-extraccion-corte-y-lotes.md`](./MediCitas/documentacion/02-extraccion-corte-y-lotes.md) | Esquema `olap_extract`, extracción incremental por watermark (`updated_at`, `appointment_id`), manejo de lotes auditables y control de versiones. |
| 03 | [`03-modelo-dimensional-y-scd2.md`](./MediCitas/documentacion/03-modelo-dimensional-y-scd2.md) | Modelo dimensional en estrella (`fact_citas` y 4 dimensiones), particionado físico e implementación completa de **SCD Tipo 2** en `dim_profesional`. |
| 04 | [`04-etl-pyspark-calidad-y-publicacion.md`](./MediCitas/documentacion/04-etl-pyspark-calidad-y-publicacion.md) | Pipeline ETL en PySpark (`raw` → `staging` → `warehouse`), reglas de calidad, deduplicación, resolución por `version`, cuarentena y publicación atómica. |
| 05 | [`05-orquestacion-airflow.md`](./MediCitas/documentacion/05-orquestacion-airflow.md) | Diseño del DAG `medicitas_etapa2_olap` en Apache Airflow (6 tareas), reintentos, modo inicial/incremental, reproceso por rango (`CA4`) y recuperación ante fallos (`CA5`). |
| 06 | [`06-indicadores-y-superset.md`](./MediCitas/documentacion/06-indicadores-y-superset.md) | Definición exacta de KPIs (volumen, completitud, no-show, cancelación, reprogramación y tiempos de espera), manejo de denominadores `NULL`, vistas SQL y dashboard en Superset. |
| 07 | [`07-seguridad-aislamiento-y-privacidad.md`](./MediCitas/documentacion/07-seguridad-aislamiento-y-privacidad.md) | Exclusión de PII y datos clínicos, cuentas de mínimo privilegio en PostgreSQL OLTP, gestión de secretos y aislamiento multi-clínica con RLS en Superset (`CA7`). |
| 08 | [`08-guia-ejecucion-pruebas-y-matriz.md`](./MediCitas/documentacion/08-guia-ejecucion-pruebas-y-matriz.md) | Comandos reproducibles de arranque/ETL/limpieza, datasets reproducibles, guía de las 249 pruebas automatizadas (160 Jest + 89 Pytest), resumen de `CA8` y matriz de cumplimiento (`E2-1`–`E2-12` / `CA1`–`CA8`). |
| 09 | [`09-declaracion-ia-y-video.md`](./MediCitas/documentacion/09-declaracion-ia-y-video.md) | Guion y enlace al video demostrativo de Etapa 2, además de la declaración de uso de IA y las verificaciones técnicas realizadas por el equipo. |

---

## Evidencias Técnicas Complementarias

| Documento | Qué contiene |
|---|---|
| [`MediCitas/analytics/evidencias/ca8/informe_ca8.md`](./MediCitas/analytics/evidencias/ca8/informe_ca8.md) | Informe empírico del benchmark de optimización física `CA8` (`600,000` filas, `1.355×` de aceleración). |
| [`MediCitas/analytics/queries/optimizacion.md`](./MediCitas/analytics/queries/optimizacion.md) | Optimización de consulta SQL (agregación previa en `fact_citas` antes de `JOIN` con dimensiones sobre 5,200 filas: **20.37%** de mejora, `0.5233s` → `0.4167s`). |
| [`MediCitas/transactional/BD/diseñoDB.md`](./MediCitas/transactional/BD/diseñoDB.md) | Notas de diseño del esquema relacional OLTP. |
