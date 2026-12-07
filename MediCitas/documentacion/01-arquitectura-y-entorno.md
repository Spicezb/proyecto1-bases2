# 01. Arquitectura y Entorno — Plataforma Analítica OLAP de MediCitas (Etapa 2)

## 1. Propósito y relación con la Etapa 1 (OLTP)

La **Etapa 2** construye una plataforma analítica OLAP desacoplada sobre el núcleo transaccional de **MediCitas** entregado en la Etapa 1 (identificado en el historial Git en el commit `dc8ac6e` / tag `v1.0-etapa1-oltp`).

Mientras el OLTP atiende reservas concurrentes, autenticación OIDC en Keycloak, aislamiento RLS y caché Redis, la capa OLAP extrae cambios por lotes sin compartir carga de lectura analítica sobre las tablas operativas y sin alterar ninguna funcionalidad de la Etapa 1 (validado mediante 160 pruebas de regresión en Jest).

---

## 2. Diagrama de Arquitectura

```mermaid
flowchart LR
    subgraph OLTP["Núcleo Transaccional (Etapa 1)"]
        PG[("PostgreSQL 17 OLTP<br/>:5432<br/>esquema olap_extract<br/>usuario: medicitas_etl_reader")]
    end

    subgraph ETL["Orquestación y Procesamiento (Airflow + PySpark 3.5.3)"]
        AF["Apache Airflow 2.10.4<br/>(:8081)<br/>DAG: medicitas_etapa2_olap"]
        EX["1. extract_oltp.py<br/>Corte REPEATABLE READ<br/>Watermark compuesto"]
        SP["2. transform_spark.py<br/>PySpark local[*]<br/>Calidad + Cuarentena + SCD2"]
        PB["3. publish_warehouse.py<br/>Lock + Registry + Swap"]
        AF --> EX --> SP --> PB
    end

    subgraph LAKE["Volumen Persistente Compartido (/data/medicitas)"]
        RAW["raw/<br/>lotes .jsonl + manifest.json"]
        QUAR["quarantine/<br/>rechazados + motivo"]
        STG["staging/<br/>Parquet validado"]
        WH["warehouse/<br/>Parquet: fact_citas + 4 dims"]
        CTL["control/<br/>checkpoints + lock + registry"]
    end

    subgraph DW["DW, Catálogo y Visualización"]
        HM["Hive Metastore 3.1.3<br/>(:9083)"]
        ST["Spark Thrift Server 3.5.3<br/>(:10000 - HiveServer2)"]
        SUP["Apache Superset 4.1.1<br/>(:8088)<br/>4 Indicadores + Roles + RLS"]
    end

    PG -->|"Lectura sin PII"| EX
    EX --> RAW
    EX --> CTL
    RAW --> SP
    SP --> QUAR
    SP --> STG
    STG --> PB
    PB --> WH
    PB --> CTL
    WH <--> HM
    HM <--> ST
    WH --> ST
    ST -->|"Spark SQL (PyHive)"| SUP
```

---

## 3. Versiones, Puertos y Servicios del Ecosistema Docker

Toda la pila (Etapa 1 + Etapa 2) se levanta con un único comando `docker compose up -d --build` desde `MediCitas/` (requisito **E2-11**).

| Servicio | Imagen / Versión | Puerto Host | Rol |
| :--- | :--- | :---: | :--- |
| `gateway` | `nginx:alpine` | `3000` | API Gateway OLTP (Etapa 1) |
| `service-plataforma/clinica/recepcion/profesional` | `node:24-slim` | Internos (`3001`–`3004`) | 4 microservicios OLTP (Etapa 1) |
| `postgres` | `postgres:17` | `127.0.0.1:5432` | Base de datos OLTP + esquema `olap_extract` |
| `keycloak` | `quay.io/keycloak/keycloak:26.1` | `8080` | Identidad OIDC OLTP (Etapa 1) |
| `redis` | `redis:7-alpine` | `127.0.0.1:6379` | Caché L2 de disponibilidad OLTP (Etapa 1) |
| `postgres-analytics` | `postgres:17` | Interno (`5432`) | Metadatos aislados: `airflow_db`, `metastore_db`, `superset_db` |
| `airflow-webserver` / `airflow-scheduler` | `apache/airflow:2.10.4-python3.11` + OpenJDK 17 + `pyspark==3.5.3` + JDBC `42.7.4` | `127.0.0.1:8081` | Orquestación ETL y ejecución local de PySpark (`local[*]`) |
| `hive-metastore` | `apache/hive:3.1.3` + JDBC `42.7.4` | `127.0.0.1:9083` | Catálogo persistente de tablas Parquet |
| `spark-thrift` | `medicitas-airflow-spark:latest` (Spark `3.5.3`) | `127.0.0.1:10000` | Endpoint Spark SQL (protocolo HiveServer2) |
| `superset` | `apache/superset:4.1.1` + `pyhive==0.7.0` | `127.0.0.1:8088` | Visualización, 4 indicadores, roles y RLS |

### Inicializadores automáticos (*one-shot*, cero clics manuales)
- `analytics-db-init`: garantiza la existencia de `airflow_db`, `metastore_db` y `superset_db`.
- `hive-metastore-init`: ejecuta `schematool -dbType postgres -initSchema` de forma idempotente.
- `airflow-init`: crea las 5 zonas de `/data/medicitas`, corre `airflow db migrate` y crea el usuario administrador.
- `airflow-trigger-initial-etl`: dispara y espera la carga inicial del DAG `medicitas_etapa2_olap` si aún no existe checkpoint.
- `superset-init`: corre `superset db upgrade`, importa `medicitas_dashboard.zip`, crea vistas analíticas, usuarios restringidos (`clinica_a`, `clinica_b`) y reglas RLS.

---

## 4. Volúmenes Persistentes y Zona Compartida

- `postgres_data`: persistencia del OLTP.
- `redis_data`: persistencia AOF de Redis.
- `postgres_analytics_data`: persistencia de metadatos de Airflow, Hive Metastore y Superset.
- `datalake_data`: **volumen único compartido montado exactamente en `/data/medicitas`** en `airflow-init`, `airflow-webserver`, `airflow-scheduler`, `hive-metastore`, `spark-thrift` y `airflow-trigger-initial-etl`.

```text
/data/medicitas/
├── raw/         # Lotes crudos inmutables (.jsonl + manifest.json)
├── quarantine/  # Registros inválidos en Parquet con rejection_reason
├── staging/     # Zona de preparación validada antes de publicar
├── warehouse/   # Modelo estrella en Parquet (tablas registradas en Hive)
└── control/     # extract_checkpoint.json, load_state.json, publish_registry.json, publishing.lock
```

### Recursos de entorno de verificación
- Ejecución local en Docker Desktop (WSL2 / Linux x86_64; `JAVA_HOME` portable compatible también con macOS Apple Silicon `arm64`).
- Spark ejecutado en modo local (`local[*]`, `spark.sql.shuffle.partitions=4`, `spark.sql.session.timeZone=UTC`).
- Dockerfiles blindados contra microcortes de red mediante reintentos y timeouts extendidos en `apt-get`, `curl`, `pip` y `npm`.
