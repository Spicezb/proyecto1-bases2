# Etapa 1 — 01. Visión General, Arquitectura, Estructura y Base de Datos (PostgreSQL 17)

[Índice](../../README.md) | [E1-02. Seguridad, Permisos y Redis →](./e1-02-seguridad-permisos-y-redis.md)

---

## 1. Visión General del Sistema

**MediCitas** es una plataforma tecnológica diseñada para resolver el problema de la administración médica en entornos **multi-clínica**. Permite que diversas clínicas independientes compartan la misma infraestructura de software y base de datos, garantizando de forma absoluta que los datos médicos, administrativos y de agenda de una clínica **jamás se mezclen ni sean accesibles por otra**.

El sistema fue concebido bajo el principio de **Defensa en Profundidad (Defense in Depth)** y **Cero Confianza (Zero-Trust)**:
- Ninguna solicitud entra al sistema sin un token criptográfico emitido por Keycloak.
- Ningún microservicio confía ciegamente en lo que el usuario envía en el cuerpo de la petición (`body` o `params`); la identidad real y la clínica se resuelven en la base de datos a partir del token firmado.
- Los microservicios no tienen permiso para hacer `SELECT`, `INSERT`, `UPDATE` ni `DELETE` sobre las tablas de la base de datos: **todas las operaciones se ejecutan a través de Procedimientos Almacenados (Stored Procedures) y Funciones PL/pgSQL**.
- La base de datos aplica **Row-Level Security (RLS)** forzado a nivel de motor, de modo que incluso si una consulta intentara filtrar información de otra clínica, el motor de PostgreSQL la bloquearía de raíz.
- Los conflictos de agenda (citas duplicadas, traslapes de médicos o pacientes) no se dejan a la suerte del código en Node.js; se resuelven mediante **índices GiST y restricciones de exclusión temporal física** en la base de datos.

---

## 2. Arquitectura General y Flujo de Comunicación

El proyecto adopta una arquitectura orientada a microservicios desacoplados por dominio de negocio, coordinados por un Gateway perimetral:

```mermaid
flowchart TD
    Cliente["Cliente (Frontend / Postman)"] -->|"1. Login OIDC"| Keycloak["Keycloak (Puerto 8080 - Realm OIDC)"]
    Keycloak -->|"2. Retorna JWT RS256"| Cliente
    Cliente -->|"3. Petición HTTP + Bearer Token"| Gateway["Nginx API Gateway (Puerto 3000)"]

    Gateway -->|"/api/plataforma/ o /api/clinicas"| SvcPlataforma["service-plataforma (Puerto 3001)<br/>Pool: medicitas_admin_general"]
    Gateway -->|"/api/admin/ o /api/usuarios /api/servicios..."| SvcClinica["service-clinica (Puerto 3002)<br/>Pool: medicitas_admin_clinica"]
    Gateway -->|"/api/recepcion/ o /api/citas /api/pacientes..."| SvcRecepcion["service-recepcion (Puerto 3003)<br/>Pool: medicitas_recepcion"]
    Gateway -->|"/api/profesional/ o /api/mi-agenda /api/notas"| SvcProfesional["service-profesional (Puerto 3004)<br/>Pool: medicitas_profesional"]

    SvcRecepcion -->|"Lee / Escribe Disponibilidad"| Redis["Redis 7 (Puerto 6379)<br/>Caché L2 (Cache-Aside)"]
    SvcClinica -.->|"Invalida Cambios de Horario / Médico"| Redis
    SvcRecepcion -.->|"Invalida Citas Agendadas / Canceladas"| Redis

    SvcPlataforma -->|"Ejecuta SPs con SET LOCAL app.clinic_id"| Postgres[("PostgreSQL 17 Multi-Tenant<br/>- 4 Usuarios con Least Privilege<br/>- Row Level Security (RLS)<br/>- GiST EXCLUDE (Anti-Overbooking)<br/>- 21 Tablas Normalizadas")]
    SvcClinica -->|"Ejecuta SPs con SET LOCAL app.clinic_id"| Postgres
    SvcRecepcion -->|"Ejecuta SPs con SET LOCAL app.clinic_id"| Postgres
    SvcProfesional -->|"Ejecuta SPs con SET LOCAL app.clinic_id"| Postgres
```

### Diagrama de Secuencia del Ciclo de Vida de una Petición

```mermaid
sequenceDiagram
    autonumber
    actor U as Usuario (Recepcionista)
    participant KC as Keycloak (OIDC)
    participant GW as Nginx Gateway (3000)
    participant SR as service-recepcion (3003)
    participant RD as Redis 7 (Caché L2)
    participant PG as PostgreSQL 17

    U->>KC: Solicita Token (user + password)
    KC-->>U: Retorna JWT firmado (RS256)
    U->>GW: POST /api/citas (Bearer Token + Body)
    GW->>SR: Proxy Pass interno a :3003/api/citas
    SR->>KC: Valida firma vía JWKS certs (RS256)
    SR->>PG: SELECT * FROM obtenercontextousuario(providerId)
    PG-->>SR: Retorna (userId, clinicId, roleId, rolename)
    SR->>SR: Middleware roles: Verifica permiso de 'recepción'
    SR->>PG: SET LOCAL app.clinic_id = clinicId
    SR->>PG: CALL reservarcita(clinicId, userId, paciente, médico, servicio, fecha)
    Note over PG: PostgreSQL verifica pertenencia, jornada laboral y GiST EXCLUDE
    PG-->>SR: Retorna appointmentId creado
    SR->>RD: Invalida llaves de disponibilidad (profesional + servicio + fecha)
    SR-->>GW: HTTP 201 Created (Cita confirmada)
    GW-->>U: HTTP 201 Created JSON
```

### El Ciclo de Vida de una Petición (Paso a Paso):
1. **Autenticación en Keycloak**: El usuario (por ejemplo, una recepcionista) envía sus credenciales al servidor de Keycloak (`medicitas-api`) y obtiene un token JWT firmado asimétricamente con el algoritmo **RS256**.
2. **Ingreso por el API Gateway**: El cliente invoca `POST http://localhost:3000/api/citas` adjuntando el encabezado `Authorization: Bearer <token>`. Nginx recibe la petición en el puerto 3000, evalúa la URI y la redirige internamente a `http://service-recepcion:3003/api/citas`.
3. **Validación de Token en Express (`auth.js`)**: El microservicio extrae la clave pública del JWKS (*JSON Web Key Set*) de Keycloak y valida que el token no haya sido alterado, que no haya expirado y que provenga de una fuente de confianza.
4. **Resolución de Contexto (`obtenercontextousuario`)**: El microservicio no confía en el `role` que viene en el JWT para consultar la base de datos. Toma el identificador único (`providerId`) y consulta a PostgreSQL mediante la función `obtenercontextousuario(providerId)`. PostgreSQL verifica que el usuario exista, esté activo y pertenezca a una clínica activa, retornando su `userId`, su `clinicId` y su rol real.
5. **Verificación de Rol en Ruta (`roles.js`)**: El middleware de ruta confirma si el rol del usuario figura dentro de los roles autorizados para consumir el recurso. Si no, rechaza inmediatamente con `403 Forbidden`.
6. **Ejecución en PostgreSQL**: Se establece la variable de sesión `SET LOCAL app.clinic_id = <clinicId>` (aislando automáticamente las tablas mediante RLS) y se ejecuta el Procedimiento Almacenado correspondiente usando el usuario de conexión del microservicio (que tiene permisos exclusivos concedidos en `BD/12-roles.sql`).
7. **Control de Concurrencia Física**: La base de datos bloquea el registro o evalúa las restricciones de exclusión (`EXCLUDE USING gist`). Si dos recepcionistas intentan reservar la misma cita en el mismo milisegundo, la base de datos lanza un error de exclusión `23P01` y el microservicio lo transforma en un `409 Conflict` perfectamente legible para el usuario.
8. **Invalidación de Caché**: Si la cita se reservó exitosamente, el servicio de recepción invalida las llaves de disponibilidad en Redis para esa clínica, fecha y profesional, asegurando que ninguna otra consulta vea horarios obsoletos.

---

## 3. Jerarquía y Estructura Completa de Carpetas

A continuación se detalla la estructura física del proyecto con la responsabilidad exacta de cada directorio y archivo:

```
MediCitas/
├── .env.example                     # Plantilla de variables de entorno para Docker Compose
├── .env.local                       # Variables de entorno para ejecución local fuera de contenedores
├── docker-compose.yml               # Orquestación global: 4 microservicios, Gateway, DB, Keycloak, Redis
├── package.json                     # Scripts de ejecución (npm test, test:concurrencia, test:gateway, etc.)
│
├── BD/                              # ================= MUNDO DE BASE DE DATOS =================
│   ├── 01-creacion.sql              # DDL: Creación de tablas, llaves foráneas y restricciones EXCLUDE
│   ├── 02-seeding.sql               # Datos iniciales (roles, especialidades, estados de citas, auditoría)
│   ├── 03-auditoriaSP.sql           # Procedimiento registrarlog y función consultarlogs
│   ├── 04-citasAgendaSP.sql         # SPs: reservarcita, reprogramarcita, cambiarestadocita, etc.
│   ├── 05-clinicasUsuariosSP.sql    # SPs: crearclinica, crearusuario, cambiarrol, obtenerdetallecita
│   ├── 06-disponibilidadSP.sql      # Funciones: consultardisponibilidad y consultardisponibilidadservicio
│   ├── 07-horariosBloqueosSP.sql    # SPs: crear/actualizar horario semanal y bloqueos excepcionales
│   ├── 08-notasClinicasSP.sql       # SPs: crearnota, consultarnota, actualizarnota
│   ├── 09-pacientesSP.sql           # SPs: crearpaciente, actualizarpaciente, consultarpacientes
│   ├── 10-profesionalesEspecialidadesSP.sql # SPs: gestión de médicos, asignación de especialidades
│   ├── 11-serviciosSP.sql           # SPs: gestión del catálogo de servicios y mapeo con médicos
│   ├── 12-roles.sql                 # Seguridad DCL: Creación de roles de BD y asignación de permisos a SPs
│   ├── 13-usuarios.sh               # Script bash que crea los usuarios de conexión LOGIN en PostgreSQL
│   ├── 14-identidad.sql             # Función segura obtenercontextousuario para resolver identidad OIDC
│   ├── 15-RLS.sql                   # Row Level Security: políticas, función app.clinic_id y rol_security
│   └── diseñoDB.md                  # Documento de diseño original del modelo relacional
│
├── gateway/                         # ================= PUERTA DE ENTRADA =====================
│   ├── Dockerfile                   # Imagen ligera de Nginx Alpine
│   └── nginx.conf                   # Reglas de enrutamiento inverso y reescritura hacia microservicios
│
├── keycloak/                        # ================= GESTIÓN DE IDENTIDAD ===================
│   └── realm-medicitas.json         # Exportación oficial del Realm: roles, clientes y usuarios semilla
│
├── pruebas/                         # ================= SUITE INTEGRAL DE PRUEBAS ==============
│   ├── jest.config.js               # Configuración de Jest con carga de variables y reporter custom
│   ├── package.json                 # Dependencias (jest, supertest, dotenv) y scripts de prueba
│   ├── reporter.js                  # Reporter personalizado para Jest con tablas formateadas y métricas
│   ├── helpers/
│   │   ├── auth.js                  # Utilidad para obtener tokens JWT firmados desde Keycloak OIDC
│   │   └── format.js                # Helper de formato ANSI: banners, badges, payloads JSON y tablas
│   ├── integracion/                 # --- PRUEBAS DE INTEGRACIÓN (E2E CONTRA DOCKER) ---
│   │   ├── concurrencia.js          # Demostración interactiva de exclusión temporal y overbooking
│   │   ├── concurrencia.test.js     # Suite Jest de estrés de concurrencia
│   │   ├── gateway.js               # Demostración interactiva de healthcheck y enrutamiento Nginx
│   │   ├── gateway.test.js          # Suite Jest para el API Gateway
│   │   ├── auth.js                  # Demostración interactiva de tokens JWT y RBAC por roles
│   │   ├── auth.test.js             # Suite Jest para validación de tokens y 4 roles
│   │   ├── aislamiento.js           # Demostración interactiva de Row Level Security (RLS)
│   │   ├── aislamiento.test.js      # Suite Jest de aislamiento multi-tenant entre clínicas
│   │   ├── invariantes.js           # Demostración interactiva de invariantes I1 a I8
│   │   └── invariantes.test.js      # Suite Jest de validación de invariantes de negocio
│   └── unitarias/                   # --- PRUEBAS UNITARIAS (LÓGICA PURA AISLADA) ---
│       ├── usuarios.js              # Demostración de creación, cambio de rol y baja lógica
│       ├── usuarios.test.js         # Suite Jest unitaria de usuarios
│       ├── clinicas.js              # Demostración de sanitización y creación de clínicas
│       ├── clinicas.test.js         # Suite Jest unitaria de sedes clínicas
│       ├── agenda.js                # Demostración de horarios semanales y bloqueos
│       ├── agenda.test.js           # Suite Jest unitaria de agenda y disponibilidad
│       ├── servicios-profesionales.js # Demostración de registro de servicios y médicos
│       ├── servicios-profesionales.test.js # Suite Jest unitaria de servicios y profesionales
│       ├── citas.js                 # Demostración del ciclo de vida completo de citas
│       └── citas.test.js            # Suite Jest unitaria del ciclo de citas
│
├── scripts/
│   └── test.js                      # Orquestador Node.js para ejecutar la suite completa de Jest
│
└── services/                        # ================= LOS 4 MICROSERVICIOS ===================
    │
    ├── admin-plataforma/            # --- MICROSERVICIO DE ADMINISTRADOR DE PLATAFORMA ---
    │   ├── Dockerfile               # Contenedor Node.js 20 Alpine (Puerto 3001)
    │   ├── package.json             # Dependencias: express, pg, jsonwebtoken, jwks-rsa
    │   └── src/
    │       ├── app.js               # Servidor Express, middlewares globales, 404 JSON y errores
    │       ├── config/database.js   # Pool de conexiones conectado como medicitas_admin_general
    │       ├── middlewares/
    │       │   ├── auth.js          # Validador de token OIDC y extractor de providerId
    │       │   └── roles.js         # Control de acceso basado en roles (RBAC)
    │       ├── repositorios/
    │       │   └── clinicas_repos.js # Llamadas a procedimientos crearclinica y consultarclinicas
    │       ├── rutas/
    │       │   └── clinicas_rts.js  # Definición de endpoints /api/clinicas
    │       └── servicios/
    │           └── clinicas_servicio.js # Lógica de negocio y orquestación de clínicas
    │
    ├── admin-clinica/               # --- MICROSERVICIO DE ADMINISTRADOR DE CLÍNICA ---
    │   ├── Dockerfile               # Contenedor Node.js 20 Alpine (Puerto 3002)
    │   ├── package.json             # Dependencias: express, pg, ioredis, jsonwebtoken, jwks-rsa
    │   └── src/
    │       ├── app.js               # Servidor Express (Puerto 3002)
    │       ├── config/
    │       │   ├── database.js      # Pool de conexiones conectado como medicitas_admin_clinica
    │       │   └── redis.js         # Cliente Redis para invalidación de caché ante cambios
    │       ├── middlewares/
    │       │   ├── auth.js          # Validación OIDC y resolución de usuario local
    │       │   └── roles.js         # Middleware RBAC
    │       ├── repositorios/
    │       │   ├── auditoria_repos.js     # Ejecución de consultarlogs
    │       │   ├── bloqueos_repos.js      # Ejecución de crearbloqueo, actualizarbloqueo, etc.
    │       │   ├── horarios_repos.js      # Ejecución de crearhorario, actualizarhorario, etc.
    │       │   ├── profesionales_repos.js # Ejecución de SPs de médicos y especialidades
    │       │   ├── servicios_repos.js     # Ejecución de SPs de servicios médicos
    │       │   └── usuarios_repos.js      # Ejecución de crearusuario, cambiarrol, etc.
    │       ├── rutas/
    │       │   ├── auditoria_rts.js       # Endpoints /api/auditoria
    │       │   ├── bloqueos_rts.js        # Endpoints /api/bloqueos
    │       │   ├── horarios_rts.js        # Endpoints /api/horarios
    │       │   ├── profesionales_rts.js   # Endpoints /api/profesionales
    │       │   ├── servicios_rts.js       # Endpoints /api/servicios
    │       │   └── usuarios_rts.js        # Endpoints /api/usuarios
    │       └── servicios/                 # Lógica de dominio e invalidación de caché
    │
    ├── recepcion/                   # --- MICROSERVICIO DE RECEPCIÓN ---
    │   ├── Dockerfile               # Contenedor Node.js 20 Alpine (Puerto 3003)
    │   ├── package.json             # Dependencias: express, pg, ioredis, jsonwebtoken
    │   └── src/
    │       ├── app.js               # Servidor Express (Puerto 3003)
    │       ├── config/
    │       │   ├── database.js      # Pool de conexiones conectado como medicitas_recepcion
    │       │   └── redis.js         # Cliente Redis L2 (lectura de caché e invalidación de citas)
    │       ├── middlewares/
    │       │   ├── auth.js          # Verificación JWT + contexto de usuario
    │       │   └── roles.js         # Control de roles
    │       ├── repositorios/
    │       │   ├── citas_repos.js         # Ejecución de reservarcita, reprogramarcita, cancelarcita
    │       │   ├── disponibilidad_repos.js# Ejecución de consultardisponibilidad (médico/servicio)
    │       │   └── pacientes_repos.js     # Ejecución de crearpaciente, actualizarpaciente
    │       ├── rutas/
    │       │   ├── citas_rts.js           # Endpoints /api/citas
    │       │   ├── disponibilidad_rts.js  # Endpoints /api/disponibilidad
    │       │   └── pacientes_rts.js       # Endpoints /api/pacientes
    │       └── servicios/                 # Orquestación con Redis L2 (Cache-Aside Pattern)
    │
    └── profesional/                 # --- MICROSERVICIO DEL PROFESIONAL DE SALUD ---
        ├── Dockerfile               # Contenedor Node.js 20 Alpine (Puerto 3004)
        ├── package.json             # Dependencias: express, pg, jsonwebtoken
        └── src/
            ├── app.js               # Servidor Express (Puerto 3004)
            ├── config/database.js   # Pool de conexiones conectado como medicitas_profesional
            ├── middlewares/
            │   ├── auth.js          # Verificación JWT + contexto del médico
            │   └── roles.js         # Control de roles
            ├── repositorios/
            │   ├── miagenda_repos.js # Ejecución de consultaragenda, cambiar estado y notas
            │   └── notas_repos.js    # Ejecución de crearnota, actualizarnota, consultarnota
            ├── rutas/
            │   ├── miagenda_rts.js  # Endpoints /api/mi-agenda
            │   └── notas_rts.js     # Endpoints /api/notas
            └── servicios/           # Lógica médica, desenlace de citas e historial clínico
```
---

## 4. Mundo de la Base de Datos (PostgreSQL 17)

La base de datos es el núcleo inviolable del sistema. No se limita a almacenar registros pasivos: **gobierna las reglas de negocio, la concurrencia física, el aislamiento entre clínicas y la auditoría legal**.

### 4.1. Modelo Entidad-Relación y Tablas

El esquema relacional cuenta con **21 tablas normalizadas**, diseñadas para garantizar integridad referencial y soportar el modelo multi-tenant:

| # | Tabla | Propósito y Descripción |
|---|---|---|
| 1 | `roles` | Catálogo de roles del sistema (`administrador de plataforma`, `administrador de clínica`, `recepción`, `profesional de salud`). |
| 2 | `clinics` | Entidad raíz del modelo multi-tenant. Almacena el nombre, la zona horaria oficial (`clinictimezone`, ej. `America/Guatemala`) y el creador. |
| 3 | `users` | Usuarios del sistema. Contiene el `providerid` (vínculo con Keycloak), identificación, datos personales, rol y la clínica a la que pertenece (`NULL` únicamente para el admin general). |
| 4 | `specialties` | Catálogo maestro de especialidades médicas (Medicina General, Pediatría, Odontología, Cardiología, etc.). |
| 5 | `professionals` | Registro profesional del médico (número de colegiado o licencia médica `licenseid`). Un profesional físico puede operar en distintas clínicas mediante asignaciones. |
| 6 | `professionalspecialties` | Mapeo Many-to-Many entre profesionales y especialidades que poseen. |
| 7 | `clinicprofessionals` | Vínculo contractual y operativo de un profesional dentro de una clínica específica. Contiene su estado activo/inactivo. |
| 8 | `patients` | Datos del paciente físico (cédula o identificación única nacional, nombre, teléfono, email, fecha de nacimiento). |
| 9 | `clinicpatients` | Relación de un paciente con una clínica específica. Permite que un mismo paciente tenga expedientes y citas en clínicas distintas sin mezclar datos. |
| 10 | `services` | Catálogo de servicios médicos ofrecidos con su especialidad requerida (`specialtyid`). |
| 11 | `clinicservices` | Servicios habilitados en una clínica particular, con su duración oficial en minutos (`durationminutes`) y precio de referencia. |
| 12 | `clinicprofessionalservices` | Mapeo que define qué profesionales de la clínica están habilitados para prestar qué servicios médicos específicos. |
| 13 | `professionalschedules` | Horarios semanales recurrentes del médico (día de la semana 0-6, hora de inicio `starttime` y hora de fin `endtime`). |
| 14 | `appointmentstatuses` | Catálogo de estados de una cita (`programada`, `reprogramada`, `cancelada`, `atendida`, `ausente`). |
| 15 | `appointments` | Registro de citas médicas. Contiene fecha y hora de inicio (`date`), fecha y hora fin (`enddatetime`), paciente, médico, servicio, estado y motivo de cancelación. |
| 16 | `clinicalnotes` | Expediente o nota médica generada tras la atención de una cita. Relación 1 a 1 con la cita (`UNIQUE (appointmentid)`). |
| 17 | `scheduleblocks` | Bloqueos temporales excepcionales de la agenda del médico (vacaciones, capacitaciones, emergencias) definidos por un rango temporal. |
| 18 | `auditactions` | Catálogo de acciones de auditoría (`CREATE`, `UPDATE`, `DELETE`, `LOGIN`, etc.). |
| 19 | `auditresults` | Catálogo de resultados de la acción (`EXITO`, `FALLO`). |
| 20 | `audittables` | Catálogo de tablas auditadas para facilitar búsquedas y reportes forenses. |
| 21 | `auditlogs` | Registro inmutable de auditoría médica y administrativa. |

```mermaid
erDiagram
    clinics ||--o{ users : "pertenece"
    roles ||--o{ users : "rol"
    clinics ||--o{ clinicprofessionals : "contrata"
    professionals ||--o{ clinicprofessionals : "asignación"
    users ||--|| clinicprofessionals : "cuenta"
    specialties ||--o{ professionalspecialties : "clasifica"
    professionals ||--o{ professionalspecialties : "posee"
    specialties ||--o{ services : "requerida"
    clinics ||--o{ clinicservices : "ofrece"
    services ||--o{ clinicservices : "base"
    clinicprofessionals ||--o{ clinicprofessionalservices : "brinda"
    clinicservices ||--o{ clinicprofessionalservices : "habilitado"
    patients ||--o{ clinicpatients : "expediente"
    clinics ||--o{ clinicpatients : "adscrito"
    clinicprofessionals ||--o{ professionalschedules : "horario"
    clinicprofessionals ||--o{ scheduleblocks : "bloqueo"
    clinicpatients ||--o{ appointments : "paciente"
    clinicprofessionals ||--o{ appointments : "médico"
    clinicservices ||--o{ appointments : "servicio"
    appointmentstatuses ||--o{ appointments : "estado"
    appointments ||--o| clinicalnotes : "nota"
    clinics ||--o{ auditlogs : "auditoría"
```

---

### 4.2. Principio Rector: Cero SQL Directo desde el Backend

En MediCitas existe una regla de oro inviolable:  
**Los microservicios tienen terminantemente prohibido ejecutar sentencias SQL directas (`SELECT * FROM ...`, `INSERT INTO ...`, `UPDATE ...`, `DELETE ...`).**

#### ¿Por qué se tomó esta decisión?
1. **Inmunidad contra SQL Injection**: Al no concatenar ni ejecutar sentencias arbitrarias, la superficie de ataque por inyección SQL queda reducida a cero.
2. **Encapsulamiento de Lógica en la Base de Datos**: Las validaciones complejas (como verificar que un médico no tenga citas pendientes antes de darle de baja, o que el servicio pertenezca a la misma clínica) se resuelven en el mismo motor de base de datos dentro de transacciones atómicas seguras.
3. **Auditoría Transaccional Garantizada**: Los Procedimientos Almacenados registran internamente el log de auditoría en la tabla `auditlogs` dentro de la misma transacción. Si la operación falla, todo hace rollback; si tiene éxito, la acción queda grabada de forma indeleble.
4. **Independencia del Backend**: El código de Node.js actúa como un orquestador HTTP ligero y seguro. Si mañana se reescribe un microservicio en Go, Rust o Python, las reglas de negocio y seguridad en PostgreSQL siguen intactas.

---

### 4.3. Prevención de Conflictos y Concurrencia Física (GIST y EXCLUDE)

Uno de los problemas más críticos en sistemas médicos es el **Overbooking (sobre-reserva de citas)** provocado por condiciones de carrera (Race Conditions) cuando dos recepcionistas hacen clic al mismo tiempo para reservar el mismo espacio horario.

En MediCitas, este problema **no se resuelve con código JavaScript en Node.js**, ya que múltiples instancias de microservicios o peticiones concurrentes provocarían desfases. Se resolvió a **nivel físico en el motor de base de datos** utilizando la extensión `btree_gist` y restricciones de exclusión `EXCLUDE USING gist`:

```sql
-- 1. Evitar traslapes de citas para el mismo profesional médico:
CONSTRAINT excludecitasprofesional EXCLUDE USING gist (
    clinicprofessionalid WITH =,
    tstzrange(date, enddatetime, '[)') WITH &&
) WHERE (statusid IN (1, 2)); -- Solo aplica a citas 'programada' o 'reprogramada'

-- 2. Evitar que un mismo paciente tenga dos citas al mismo tiempo en la misma clínica:
CONSTRAINT excludecitaspaciente EXCLUDE USING gist (
    clinicid WITH =,
    clinicpatientid WITH =,
    tstzrange(date, enddatetime, '[)') WITH &&
) WHERE (statusid IN (1, 2));

-- 3. Evitar que se traslapen dos bloqueos de agenda para un mismo profesional:
CONSTRAINT excludescheduleblocks EXCLUDE USING gist (
    clinicprofessionalid WITH =,
    tstzrange(startdatetime, enddatetime, '[)') WITH &&
);

-- 4. Evitar que los horarios semanales del profesional colisionen entre sí:
CONSTRAINT excludeprofessionalschedules EXCLUDE USING gist (
    clinicprofessionalid WITH =,
    day WITH =,
    timerange(starttime, endtime, '[)') WITH &&
);
```

#### ¿Cómo opera esto en la práctica?
Cuando dos transacciones concurrentes intentan insertar citas que se solapan temporalmente para el mismo médico, el índice GiST detecta la colisión a nivel de página de disco e interrumpe la segunda transacción arrojando el código de error nativo de PostgreSQL **`23P01` (`exclusion_violation`)**.  
El backend atrapa este código y responde inmediatamente con un **HTTP 409 Conflict** indicando: *"El espacio solicitado no está disponible o ya fue reservado."*

---

### 4.4. Aislamiento Multi-Tenant: Row-Level Security (RLS) y `app.clinic_id`

Para que una clínica nunca pueda ver ni alterar información de otra, se implementó **Row-Level Security (RLS)** nativo de PostgreSQL (`BD/15-RLS.sql`).

#### Mecanismo de Funcionamiento:
1. Las tablas sensibles poseen políticas activadas con `FORCE ROW LEVEL SECURITY`:
   - `clinicpatients`
   - `clinicprofessionals`
   - `clinicservices`
   - `appointments`
   - `auditlogs`
   - `clinicprofessionalservices`
   - `professionalschedules`
   - `scheduleblocks`
   - `clinicalnotes`
2. En cada conexión a la base de datos, el backend establece una variable de configuración de sesión temporal mediante:
   ```sql
   SET LOCAL app.clinic_id = '<clinicId>';
   ```
3. La función de base de datos `obtener_clinic_id()` extrae este valor de la sesión:
   ```sql
   CREATE OR REPLACE FUNCTION obtener_clinic_id() RETURNS INTEGER AS $$
       SELECT NULLIF(current_setting('app.clinic_id', true), '')::INTEGER;
   $$ LANGUAGE SQL STABLE;
   ```
4. Las políticas aplican filtros transparentes e inviolables:
   ```sql
   CREATE POLICY appointments_isolation ON appointments
   FOR ALL
   USING (clinicid = obtener_clinic_id())
   WITH CHECK (clinicid = obtener_clinic_id());
   ```
5. **Efecto de Seguridad**: Incluso si un atacante lograra vulnerar el código del backend o manipular parámetros, cualquier consulta ejecutada bajo esa sesión solo verá las filas que pertenezcan estrictamente a su propia clínica.

---

### 4.5. Principio de Menor Privilegio: 4 Roles Técnicos y 4 Usuarios de Conexión

Siguiendo el principio de menor privilegio (*Principio de Mínimo Privilegio*), no existe un usuario "superadministrador" compartido por toda la aplicación. En su lugar, el sistema está dividido en **4 usuarios de conexión independientes**, cada uno con su propia contraseña y vinculado a un rol técnico que solo puede ejecutar sus Procedimientos Almacenados específicos (`BD/12-roles.sql` y `BD/13-usuarios.sh`):

| Microservicio | Usuario de Conexión | Rol Técnico de Base de Datos |
|---|---|---|
| `service-plataforma` | `medicitas_admin_general` | `rol_admin_general` |
| `service-clinica` | `medicitas_admin_clinica` | `rol_admin_clinica` |
| `service-recepcion` | `medicitas_recepcion` | `rol_recepcion` |
| `service-profesional` | `medicitas_profesional` | `rol_profesional` |

#### Blindaje del Esquema `public`:
- Se ejecutó `REVOKE ALL ON SCHEMA public FROM PUBLIC;`
- Se ejecutó `REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM PUBLIC, rol_admin_general, rol_admin_clinica, rol_recepcion, rol_profesional;`
- Se ejecutó `REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, ...`
- Ninguno de los 4 usuarios tiene permiso para hacer consultas directas a ninguna tabla.
- Únicamente el rol interno `rol_security` (creado como `NOBYPASSRLS` y propietario de las rutinas con `SECURITY DEFINER`) tiene acceso para operar las tablas a través de los procedimientos.

---

### 4.6. Catálogo Exhaustivo de Procedimientos y Funciones Almacenadas

Todos los Procedimientos y Funciones del sistema están catalogados a continuación, indicando el archivo fuente, los parámetros y qué rol técnico tiene permiso de ejecución:

#### Archivo `BD/03-auditoriaSP.sql`
- **`registrarlog(...)`**: Procedimiento interno sin acceso público. Registra acciones en la bitácora `auditlogs`. Invocado por los demás procedimientos.
- **consultarlogs(p_clinicid, p_auditpersonid, p_filterpersonid, p_clinicpatientid, p_startdate, p_enddate)**: Función que retorna los registros de auditoría enriquecidos mediante JOINs (con identificación y nombre del usuario ejecutor, nombre legible de la acción, tabla y resultado). Permiso concedido a: 
ol_admin_clinica.

#### Archivo `BD/04-citasAgendaSP.sql`
- **`reservarcita(p_clinicid, p_auditpersonid, p_clinicpatientid, p_clinicprofessionalid, p_clinicserviceid, p_date, OUT p_appointmentid)`**: Reserva una cita tras validar que el paciente y médico pertenezcan a la clínica, que el médico preste el servicio, y que el horario esté dentro de su jornada laboral y fuera de bloqueos. Permiso concedido a: `rol_admin_clinica`, `rol_recepcion`.
- **`reprogramarcita(p_clinicid, p_auditpersonid, p_appointmentid, p_clinicserviceid, p_newdate)`**: Cambia la fecha o servicio de una cita vigente ('programada' o 'reprogramada'). Permiso concedido a: `rol_admin_clinica`, `rol_recepcion`.
- **`cambiarestadocita(p_clinicid, p_auditpersonid, p_appointmentid, p_newstatusid, p_cancellationreason)`**: Gestiona la máquina de estados de una cita (cancelar, atender, marcar ausente). Valida permisos por rol (ej. el médico solo puede atender citas propias y una vez llegada la hora). Permiso concedido a: `rol_admin_clinica`, `rol_recepcion`, `rol_profesional`.
- **`consultaragenda(p_clinicid, p_auditpersonid, p_date, p_clinicprofessionalid)`**: Retorna la lista detallada de citas del día. Si quien consulta es un médico, solo puede consultar su propia agenda; si es recepción o admin, puede ver la agenda de cualquier médico de la clínica. Permiso concedido a: `rol_admin_clinica`, `rol_recepcion`, `rol_profesional`.
- **`consultarcitaspaciente(p_clinicid, p_auditpersonid, p_clinicpatientid)`**: Retorna el historial de citas de un paciente. Permiso concedido a: `rol_admin_clinica`, `rol_recepcion`, `rol_profesional`.
- **`contarcitasporestado(p_clinicid, p_auditpersonid, p_startdate, p_enddate)`**: Retorna el conteo consolidado de citas agrupadas por estado en un rango de fechas. Permiso concedido a: `rol_admin_clinica`, `rol_recepcion`.

#### Archivo `BD/05-clinicasUsuariosSP.sql`
- **`crearclinica(p_platformuserid, p_name, p_timezone, p_adminproviderid, p_adminidentification, p_adminname, p_adminlastname, p_adminemail, p_adminphone, OUT p_clinicid)`**: Crea la clínica y su usuario administrador local en una sola transacción atómica. Permiso concedido a: `rol_admin_general`.
- **`consultarclinicas(p_platformuserid)`**: Lista todas las clínicas registradas en el sistema. Permiso concedido a: `rol_admin_general`.
- **`crearusuario(p_clinicid, p_auditpersonid, p_providerid, p_roleid, p_identification, p_name, p_lastname, p_email, p_phone)`**: Registra un usuario local (médico, recepcionista o admin) en la clínica. Permiso concedido a: `rol_admin_clinica`.
- **`cambiarrolusuario(p_clinicid, p_auditpersonid, p_userid, p_roleid)`**: Actualiza el rol de un usuario existente. Permiso concedido a: `rol_admin_clinica`.
- **`desactivarusuario(p_clinicid, p_auditpersonid, p_userid)`**: Realiza la baja lógica (`isactive = false`) de un usuario que no sea el administrador principal. Permiso concedido a: `rol_admin_clinica`.
- **`consultarusuarios(p_clinicid, p_auditpersonid)`**: Retorna todos los usuarios de la clínica. Permiso concedido a: `rol_admin_clinica`.
- **`obtenerdetallecita(p_clinicid, p_auditpersonid, p_appointmentid)`**: Retorna la fecha, paciente y profesional de una cita para efectos de auditoría o invalidación. Permiso concedido a: `rol_admin_clinica`, `rol_recepcion`.

#### Archivo `BD/06-disponibilidadSP.sql`
- **`consultardisponibilidad(p_clinicid, p_auditpersonid, p_clinicprofessionalid, p_date)`**: Calcula los bloques libres (slots) de un médico específico en una fecha dada, cruzando su jornada laboral contra bloqueos y citas existentes. Permiso concedido a: `rol_recepcion`, `rol_profesional`.
- **`consultardisponibilidadservicio(p_clinicid, p_auditpersonid, p_clinicserviceid, p_date)`**: Encuentra todos los profesionales de la clínica que ofrecen ese servicio y calcula los bloques de disponibilidad disponibles para cada uno. Permiso concedido a: `rol_recepcion`, `rol_profesional`.

#### Archivo `BD/07-horariosBloqueosSP.sql`
- **`crearhorario(p_clinicid, p_auditpersonid, p_clinicprofessionalid, p_day, p_starttime, p_endtime, OUT p_scheduleid)`**: Registra la jornada semanal de un médico. Permiso concedido a: `rol_admin_clinica`, `rol_profesional`.
- **`actualizarhorario(p_clinicid, p_auditpersonid, p_scheduleid, p_day, p_starttime, p_endtime, p_isactive)`**: Modifica una jornada existente. Permiso concedido a: `rol_admin_clinica`, `rol_profesional`.
- **`consultarhorarios(p_clinicid, p_auditpersonid, p_clinicprofessionalid)`**: Consulta las jornadas semanales. Permiso concedido a: `rol_admin_clinica`, `rol_profesional`.
- **`crearbloqueo(p_clinicid, p_auditpersonid, p_clinicprofessionalid, p_startdatetime, p_enddatetime, p_reason, OUT p_blockid)`**: Registra un bloqueo de agenda verificando que no existan citas ya programadas en ese lapso. Permiso concedido a: `rol_admin_clinica`, `rol_profesional`.
- **`actualizarbloqueo(p_clinicid, p_auditpersonid, p_blockid, p_startdatetime, p_enddatetime, p_reason, p_isactive)`**: Modifica o cancela un bloqueo. Permiso concedido a: `rol_admin_clinica`, `rol_profesional`.
- **`consultarbloqueos(p_clinicid, p_auditpersonid, p_clinicprofessionalid, p_startdate, p_enddate)`**: Lista los bloqueos temporales. Permiso concedido a: `rol_admin_clinica`, `rol_profesional`.

#### Archivo `BD/08-notasClinicasSP.sql`
- **`crearnota(p_clinicid, p_auditpersonid, p_appointmentid, p_content, OUT p_noteid)`**: Registra la nota médica de una cita que ya fue marcada como 'atendida'. Solo el médico asignado a la cita puede crearla. Permiso concedido a: `rol_profesional`.
- **`actualizarnota(p_clinicid, p_auditpersonid, p_noteid, p_content)`**: Permite corregir o ampliar la nota clínica (solo por el médico autor). Permiso concedido a: `rol_profesional`.
- **`consultarnota(p_clinicid, p_auditpersonid, p_appointmentid)`**: Consulta la nota médica de una cita atendida. Permiso concedido a: `rol_profesional`.

#### Archivo `BD/09-pacientesSP.sql`
- **`crearpaciente(p_clinicid, p_auditpersonid, p_identification, p_name, p_phone, p_email, p_birthdate, OUT p_clinicpatientid)`**: Registra un paciente en la clínica (crea o asocia el registro físico). Permiso concedido a: `rol_admin_clinica`, `rol_recepcion`.
- **`actualizarpaciente(p_clinicid, p_auditpersonid, p_clinicpatientid, p_name, p_phone, p_email, p_birthdate, p_isactive)`**: Actualiza datos de contacto o estado del paciente en la clínica. Permiso concedido a: `rol_admin_clinica`, `rol_recepcion`.
- **`consultarpacientes(p_clinicid, p_auditpersonid, p_search)`**: Busca y lista pacientes por nombre o cédula. Permiso concedido a: `rol_admin_clinica`, `rol_recepcion`, `rol_profesional`.

#### Archivo `BD/10-profesionalesEspecialidadesSP.sql`
- **`crearprofesional(p_clinicid, p_auditpersonid, p_userid, p_licenseid, OUT p_clinicprofessionalid)`**: Vincula a un usuario con rol médico a la clínica y le asigna su número de licencia. Permiso concedido a: `rol_admin_clinica`.
- **`actualizarprofesional(p_clinicid, p_auditpersonid, p_clinicprofessionalid, p_licenseid, p_isactive)`**: Actualiza la licencia o da de baja al profesional (validando que no tenga citas futuras reservadas). Permiso concedido a: `rol_admin_clinica`.
- **`consultarprofesionales(p_clinicid, p_auditpersonid)`**: Lista los profesionales activos de la clínica con sus especialidades. Permiso concedido a: `rol_admin_clinica`.
- **`asignarespecialidad(p_clinicid, p_auditpersonid, p_clinicprofessionalid, p_specialtyid)`**: Agrega una especialidad al médico. Permiso concedido a: `rol_admin_clinica`.
- **`actualizarprofesionalespecialidades(p_clinicid, p_auditpersonid, p_clinicprofessionalid, p_specialties)`**: Sincroniza en lote las especialidades del profesional. Permiso concedido a: `rol_admin_clinica`.

#### Archivo `BD/11-serviciosSP.sql`
- **`crearservicio(p_clinicid, p_auditpersonid, p_name, p_specialtyid, p_durationminutes, OUT p_clinicserviceid)`**: Crea un nuevo servicio médico en la clínica especificando su especialidad y duración. Permiso concedido a: `rol_admin_clinica`.
- **`actualizarservicio(p_clinicid, p_auditpersonid, p_clinicserviceid, p_durationminutes, p_isactive)`**: Actualiza la duración o desactiva un servicio. Permiso concedido a: `rol_admin_clinica`.
- **`consultarservicios(p_clinicid, p_auditpersonid)`**: Lista los servicios disponibles en la clínica. Permiso concedido a: `rol_admin_clinica`.
- **`asignarservicioprofesional(p_clinicid, p_auditpersonid, p_clinicprofessionalid, p_clinicserviceid)`**: Habilita a un médico para brindar un servicio específico, validando previamente que el médico posea la especialidad requerida por el servicio. Permiso concedido a: `rol_admin_clinica`.
- **`consultarserviciosprofesional(p_clinicid, p_auditpersonid, p_clinicprofessionalid)`**: Retorna los servicios que presta un médico específico. Permiso concedido a: `rol_admin_clinica`.

#### Archivo `BD/14-identidad.sql`
- **`obtenercontextousuario(p_providerid)`**: Función con `SECURITY DEFINER` que traduce el `preferred_username` del JWT en el `userid`, `clinicid`, `roleid` y `rolename` oficial de PostgreSQL. Permiso concedido a: `rol_admin_general`, `rol_admin_clinica`, `rol_recepcion`, `rol_profesional`.

---

### 4.7. Mecanismo de Auditoría Inmutable

Cada vez que se ejecuta una acción sensible en el sistema (agendar, reprogramar, cancelar una cita, modificar un horario o cambiar un rol), los Procedimientos Almacenados invocan internamente al procedimiento `registrarlog(...)`:

```sql
CALL registrarlog(
    p_clinicid        => p_clinicid,
    p_auditpersonid   => p_auditpersonid,
    p_auditactionid   => 1, -- CREATE / UPDATE / DELETE
    p_audittableid    => 15, -- APPOINTMENTS
    p_auditrecordid   => v_appointmentid,
    p_auditresultid   => 1, -- ÉXITO
    p_clinicpatientid => p_clinicpatientid
);
```

#### Propiedades del Sistema de Auditoría:
1. **Inmutabilidad**: La tabla `auditlogs` no tiene operaciones de `UPDATE` ni `DELETE` expuestas a ningún rol de usuario.
2. **Contexto Forense Completo**: Registra quién realizó la acción (`auditpersonid`), en qué clínica (`clinicid`), qué tabla fue afectada (`audittableid`), qué registro específico (`auditrecordid`), a qué paciente involucró (`clinicpatientid`) y la marca de tiempo exacta del servidor (`createdat`).
3. **Consulta Segura (`consultarlogs`)**: Únicamente el Administrador de la Clínica correspondiente puede consultar su propia bitácora de auditoría mediante la ruta `/api/auditoria`.
---


---

[Índice](../../README.md) | [E1-02. Seguridad, Permisos y Redis →](./e1-02-seguridad-permisos-y-redis.md)
