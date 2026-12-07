# 07. Seguridad, Aislamiento y Privacidad

[← 06. Indicadores y Superset](./06-indicadores-y-superset.md) | [Índice](../../README.md#documentación-etapa-2-plataforma-analítica-olap) | [08. Guía de Ejecución, Pruebas y Matriz →](./08-guia-ejecucion-pruebas-y-matriz.md)

---

## 1. Principio de Privacidad y Datos Sintéticos

La plataforma analítica de **MediCitas** opera exclusivamente sobre **datos sintéticos** generados de forma reproducible (`MediCitas/transactional/BD/18-seeding-olap.sql`, `MediCitas/analytics/datasets/control_dataset.sql` y `MediCitas/analytics/jobs/benchmark_ca8.py`).

En cumplimiento de **E2-11** (privacidad y minimización de datos), el pipeline analítico excluye completamente información clínica sensible y datos personales identificables (PII):

| Dato excluido en OLAP | Tabla origen en OLTP | Medida técnica aplicada |
|---|---|---|
| Notas clínicas (`clinicalnotes`) | `public.clinicalnotes` | Sin permiso `SELECT` para `rol_etl_definer` ni función en `olap_extract`. |
| Cédula / identificación (`identification`) | `public.patients` | No proyectada en `olap_extract.fn_extract_appointments` ni otorgada por columna. |
| Correo electrónico (`email`) | `public.patients`, `public.professionals`, `public.users` | Sin permiso `SELECT` por columna; jamás sale de PostgreSQL OLTP. |
| Teléfono (`phone`) | `public.patients`, `public.clinics` | Sin permiso `SELECT` por columna; ausente en `raw/`, `staging/` y `warehouse/`. |
| Direcciones / credenciales | `public.users`, Keycloak | Completamente fuera del esquema `olap_extract`. |

> **Verificación automatizada:** `test_validaciones_etl_avanzadas.py` y `test_schemas_y_normalizacion.py` validan que ninguna columna PII o clínica aparezca en los DataFrames ni en los archivos Parquet publicados.

---

## 2. Mínimo Privilegio en PostgreSQL OLTP

La extracción hacia la plataforma analítica **no utiliza** el superusuario `postgres` ni las cuentas operativas de los microservicios. Se implementa un aislamiento en tres niveles dentro de `MediCitas/transactional/BD/16-olap-extraccion.sql` y `MediCitas/transactional/BD/17-olap-usuario.sh`:

1. **`rol_etl_definer` (`NOLOGIN`, `BYPASSRLS`):**
   - Es el propietario de las funciones `SECURITY DEFINER` del esquema `olap_extract`.
   - Solo recibe privilegios `SELECT` **a nivel de columna** exclusivamente sobre columnas no sensibles (identificadores surrogate, `clinicid`, `professionalid`, `serviceid`, `specialtyid`, `status`, timestamps, `version`, `previousappointmentid`, nombres de clínica/especialidad/servicio/profesional).
   - No tiene permisos sobre `public.clinicalnotes`, `public.patients`, `public.users` ni `public.auditlog`.
2. **`rol_etl_lectura` (`NOLOGIN`, `NOBYPASSRLS`):**
   - Tiene `REVOKE ALL` sobre el esquema `public` y todas sus tablas.
   - Solo posee `USAGE` sobre `olap_extract` y `EXECUTE` sobre las funciones controladas de extracción (`fn_extract_appointments`, `fn_extract_clinics`, `fn_extract_professionals`, `fn_extract_specialties`, `fn_extract_services`, `fn_extract_professional_specialties`).
3. **`medicitas_etl_reader` (`LOGIN`, miembro de `rol_etl_lectura`):**
   - Cuenta única utilizada por `extract_oltp.py` (credencial inyectada vía variable de entorno `OLTP_ETL_PASSWORD`).
   - Cualquier intento de hacer `SELECT * FROM public.appointments`, `public.patients` o `public.clinicalnotes` falla con `permission denied`.

---

## 3. Aislamiento Multi-Clínica en Apache Superset (CA7)

Para demostrar el aislamiento estricto de datos por clínica (**E2-11 / CA7**), el script de inicialización de Superset (`MediCitas/analytics/superset/init_superset.py`) provisiona cuentas restringidas independientes de la cuenta administrativa:

| Cuenta Superset | Rol asignado | Filtro RLS aplicado | Alcance visible |
|---|---|---|---|
| `admin` | `Admin` | Ninguno (administración de plataforma) | Todas las clínicas y configuración |
| `clinica_a` | `ClinicViewerA` (restringido) | `clinic_id = 1` (en todos los datasets y vistas expuestos) | Exclusivamente registros de Clínica 1 |
| `clinica_b` | `ClinicViewerB` (restringido) | `clinic_id = 2` (en todos los datasets y vistas expuestos) | Exclusivamente registros de Clínica 2 |

### Restricciones aplicadas a las cuentas de clínica (`ClinicViewerA` / `ClinicViewerB`)

- **RLS en todas las capas expuestas:** las reglas de Row Level Security se aplican sobre `fact_citas` y sobre **todas las vistas analíticas** (`vw_base_citas`, `vw_kpi_mensual_clinica`, `vw_kpi_mensual_especialidad`, `vw_kpi_mensual_profesional`, `vw_reprogramacion_detalle`, `vw_tiempos_espera_mensual`).
- **SQL Lab deshabilitado:** las peticiones a `/api/v1/sqllab/execute/` devuelven `403 Forbidden`.
- **Edición bloqueada:** las cuentas de clínica reciben `403 Forbidden` al intentar acceder o modificar `/api/v1/dataset/`, `/api/v1/rowlevelsecurity/` y `/api/v1/database/`.
- **Evidencia verificada:** `MediCitas/analytics/tests/test_ca7_aislamiento_superset.py` ejecuta 6 pruebas reales contra la API HTTP de Superset (`http://superset:8088`) verificando login, CSRF, aislamiento de datos por `clinic_id` en gráficos/dashboards y códigos `403` en todos los endpoints administrativos y SQL Lab.

---

## 4. Gestión de Secretos y Protección del Almacenamiento

- **Secretos externalizados:** todas las contraseñas y claves (`POSTGRES_PASSWORD`, `OLTP_ETL_PASSWORD`, `ANALYTICS_DB_PASSWORD`, `AIRFLOW_ADMIN_PASSWORD`, `SUPERSET_SECRET_KEY`, `SUPERSET_ADMIN_PASSWORD`, credenciales de Keycloak y cuentas restringidas) residen en `MediCitas/.env` (excluido en `.gitignore`) y se documentan con valores de plantilla en `MediCitas/.env.example`.
- **Cero secretos o dependencias versionados:** verificado con `git ls-files` (sin `.env`, `node_modules`, `.venv` ni `__pycache__`).
- **Acceso restringido al almacén analítico y Metastore:**
  - Los directorios `/data/medicitas/{raw,staging,warehouse,audit,control}` solo se montan dentro de los contenedores analíticos autorizados (`airflow-*`, `spark-thrift`, `hive-metastore`).
  - Los servicios OLTP (`gateway`, `auth-service`, `catalog-service`, `appointment-service`, `clinical-service`) y los usuarios finales de Superset no tienen acceso al sistema de archivos analítico ni al puerto Thrift interno del Hive Metastore (`9083`), que únicamente se expone en la red interna de Docker (`medicitas-net`).

---

[← 06. Indicadores y Superset](./06-indicadores-y-superset.md) | [Índice](../../README.md#documentación-etapa-2-plataforma-analítica-olap) | [08. Guía de Ejecución, Pruebas y Matriz →](./08-guia-ejecucion-pruebas-y-matriz.md)
