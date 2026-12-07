# Etapa 1 — 02. Seguridad (Keycloak), Matriz de Permisos y Caché L2 (Redis 7)

[← E1-01. Arquitectura y BD](./e1-01-arquitectura-estructura-y-bd.md) | [Índice](../../README.md) | [E1-03. Endpoints, Errores y Decisiones →](./e1-03-endpoints-errores-y-decisiones.md)

---

## 5. Seguridad, Identidad y Autorización (Keycloak + PostgreSQL)

La autenticación y autorización en MediCitas opera como un modelo híbrido donde **Keycloak gestiona las credenciales y emisión de tokens**, pero **PostgreSQL es la fuente última de la verdad respecto a los permisos y clínicas**.

### 5.1. El Token JWT y su Validación Criptográfica Asimétrica (RS256 / JWKS)

Cuando un usuario inicia sesión, Keycloak emite un JSON Web Token (JWT) firmado con su clave privada mediante el algoritmo asimétrico **RS256**.

Cada microservicio incluye el middleware `middlewares/auth.js` que implementa:
1. **Descarga dinámica de claves públicas vía JWKS**: Utiliza la librería `jwks-rsa` para consultar el endpoint oficial de Keycloak:
   `${KEYCLOAK_URL}/realms/medicitas/protocol/openid-connect/certs`
2. **Caché y Rate Limiting de Claves**: Las claves públicas se cachean en memoria durante 10 minutos con un límite de peticiones para no saturar a Keycloak.
3. **Verificación Estricta**: Se verifica la firma criptográfica y la vigencia del token (`exp`). Si el token está expirado o fue alterado, se rechaza inmediatamente con `401 Unauthorized`.

---

### 5.2. Resolución de Identidad Segura mediante `obtenercontextousuario`

Un error común en arquitecturas de microservicios es confiar ciegamente en los datos que viajan dentro del token JWT (por ejemplo, el `role` o un `clinicId` inyectado en el payload). Si a un usuario se le revoca el acceso o se le cambia de clínica en la base de datos, el token JWT seguiría siendo válido hasta que expire.

Para eliminar esta vulnerabilidad crítica, MediCitas implementa una **resolución de identidad local y en tiempo real**:
1. Tras validar la firma del JWT, el middleware extrae el identificador federado del usuario:
   ```javascript
   const providerId = decoded.preferred_username || decoded.sub;
   ```
2. Ejecuta inmediatamente la función en PostgreSQL:
   ```sql
   SELECT * FROM public.obtenercontextousuario($1);
   ```
3. Esta función valida en la base de datos:
   - Que el usuario exista en la tabla `users` con ese `providerid`.
   - Que el usuario esté activo (`u.isactive = TRUE`).
   - Que su rol asignado esté activo (`r.isactive = TRUE`).
   - Que su clínica pertenezca a una clínica activa (`c.isactive = TRUE`), salvo que sea el Administrador de Plataforma (cuyo `clinicid` debe ser `NULL`).
4. Si la consulta retorna filas, el middleware inyecta en la petición Express el objeto seguro de sesión:
   ```javascript
   req.user = {
       userId: resultado.rows[0].userid,
       clinicId: resultado.rows[0].clinicid,
       roleId: resultado.rows[0].roleid,
       role: resultado.rows[0].rolename,
       providerId: providerId
   };
   ```
5. Si el usuario fue dado de baja en la base de datos o su clínica fue suspendida, la función no retorna filas y el middleware bloquea la petición con `403 Forbidden: Usuario inactivo o sin clínica válida`.

```mermaid
flowchart TD
    Req["Petición HTTP entrante con Bearer JWT"] --> AuthMiddleware["auth.js Middleware"]
    AuthMiddleware --> JWKSVerify["1. Valida firma RS256 contra JWKS de Keycloak"]
    JWKSVerify -->|Firma Inválida o Expirado| Err401["HTTP 401 Unauthorized"]
    JWKSVerify -->|Firma Válida| ExtractSub["2. Extrae providerId = preferred_username"]
    ExtractSub --> QueryContext["3. Invoca SELECT * FROM obtenercontextousuario(providerId)"]
    QueryContext --> CheckStatus{"4. ¿Usuario activo, rol activo y clínica activa?"}
    CheckStatus -->|No o No Encontrado| Err403["HTTP 403 Forbidden<br/>(Usuario inactivo o sin clínica válida)"]
    CheckStatus -->|Sí| InjectUser["5. Inyecta req.user = { userId, clinicId, roleId, role, providerId }"]
    InjectUser --> RolesMiddleware["6. roles.js Middleware: Verifica rol permitido en endpoint"]
    RolesMiddleware -->|Rol No Autorizado| ErrRole403["HTTP 403 Forbidden<br/>(Acceso denegado)"]
    RolesMiddleware -->|Autorizado| NextHandler["7. Ejecuta Controlador de Ruta"]
```

---

### 5.3. El Rol de Plataforma vs Roles de Clínica

Existe una frontera absoluta entre los dos tipos de administración del sistema:
- **Administrador de Plataforma (`roleid = 1`)**:
  - No pertenece a ninguna clínica (`clinicid IS NULL`).
  - Es el único que puede crear clínicas (`crearclinica`) y listarlas (`consultarclinicas`).
  - No puede ver pacientes, citas, notas clínicas ni agendas de ninguna clínica.
- **Roles de Clínica (`roleid = 2, 3, 4`)**:
  - `2`: **Administrador de Clínica**: Gestiona usuarios, médicos, servicios, horarios de su clínica y consulta auditoría.
  - `3`: **Recepción**: Gestiona pacientes, agenda, reprograma y cancela citas de la clínica.
  - `4`: **Profesional de Salud**: Consulta su propia agenda, registra notas clínicas y desenlaces de sus citas.
  - Todos ellos tienen un `clinicid` obligatorio y RLS restringe cualquier intento de acceder a datos de otra clínica.

---

## 6. Matriz de Permisos, Extensión y Justificaciones

### 6.1. Comparativa Milimétrica: Requerimiento Original vs Sistema Implementado

La especificación original del proyecto (Página 4 del PDF de requerimientos) define la matriz de responsabilidades por actor. MediCitas cumple **al 100% y de forma milimétrica** con cada una de las facultades requeridas:

| Requerimiento Funcional (RF) | Admin Plataforma | Admin Clínica | Recepción | Profesional Salud | Cumplimiento y Justificación en MediCitas |
|---|:---:|:---:|:---:|:---:|---|
| **RF1: Alta de Clínicas** | Sí | No | No | No | Exclusivo de `service-plataforma` vía `crearclinica`. |
| **RF2: Gestión de Usuarios** | No | Sí | No | No | Exclusivo de `service-clinica` vía `crearusuario`, `cambiarrolusuario`, `desactivarusuario`. |
| **RF3: Médicos y Especialidades** | No | Sí | No | No | Exclusivo de `service-clinica` vía `crearprofesional`, `asignarespecialidad`, etc. |
| **RF4: Catálogo de Servicios** | No | Sí | No | No | Exclusivo de `service-clinica` vía `crearservicio`, `actualizarservicio`, etc. |
| **RF5: Horarios Semanales** | No | Sí | No | Sí (Propios) | Ambos pueden gestionar; el SP valida que el médico solo toque sus propios horarios. |
| **RF6: Bloqueos de Agenda** | No | Sí | No | Sí (Propios) | Ambos pueden gestionar; el SP valida propiedad si el ejecutor es médico. |
| **RF7: Registro de Pacientes** | No | Sí | Sí | No | Gestionado en `service-recepcion` (y adm. clínica) vía `crearpaciente`, `actualizarpaciente`. |
| **RF8: Consulta de Disponibilidad**| No | No | Sí | Sí (Propia) | En `service-recepcion` vía `consultardisponibilidad`. El SP valida que el médico solo vea la suya. |
| **RF9: Agendamiento de Citas** | No | Sí | Sí | No | En `service-recepcion` vía `reservarcita`. Excluye a médicos. |
| **RF10: Reprogramación de Citas** | No | Sí | Sí | No | En `service-recepcion` vía `reprogramarcita`. |
| **RF11: Cancelación de Citas** | No | Sí | Sí | No | En `service-recepcion` vía `cambiarestadocita` (estado cancelada). |
| **RF12: Desenlace de Citas** | No | No | No | Sí | En `service-profesional` vía `cambiarestadocita` (atendida/ausente). Solo el médico asignado. |
| **RF13: Desenlace Excepcional** | No | Sí | Sí | No | En `service-recepcion` vía `cambiarestadocita` (solo para citas pasadas sin desenlace). |
| **RF14: Registro de Notas Clínicas**| No | No | No | Sí | Exclusivo de `service-profesional` vía `crearnota`. |
| **RF15: Consulta/Edición de Notas** | No | No | No | Sí (Propias) | Exclusivo de `service-profesional` vía `consultarnota` y `actualizarnota` (solo autor). |
| **RF16: Historial de Citas Paciente**| No | Sí | Sí | Sí | Permitido a los 3 roles de clínica para seguimiento integral del paciente. |
| **RF17: Auditoría de Citas** | No | Sí | No | No | Exclusivo del admin clínica vía `consultarlogs`. |
| **RF18: Caché de Disponibilidad** | No | No | Sí | No | Implementado en Redis L2 dentro de `service-recepcion`. |
| **RF19: Aislamiento Multi-Tenant** | Sí | Sí | Sí | Sí | Implementado a nivel de motor en PostgreSQL mediante RLS (`BD/15-RLS.sql`). |
| **RF20: Agenda Diaria** | No | Sí | Sí | Sí (Propia) | En `citasAgendaSP.sql` vía `consultaragenda`. |
| **RF21: Reportes de Citas** | No | Sí | Sí | No | En `citasAgendaSP.sql` vía `contarcitasporestado`. |

---

### 6.2. Primera Extensión Justificada: Consulta de Profesionales para Recepción y Médico

- **Situación**: En el PDF original, el módulo de Profesionales está listado bajo la administración de clínica (RF3).
- **Extensión Implementada**: Se permitió la **lectura (GET)** de profesionales (`GET /api/profesionales` y `GET /api/profesionales/:id`) a los roles de **Recepción** y **Profesional de Salud**.
- **Justificación de Negocio y Técnica**:
  1. Cuando un paciente llama o se presenta en recepción pidiendo una cita con "la Dra. Pérez de Pediatría", el personal de recepción necesita listar a los profesionales activos de la clínica y conocer sus especialidades antes de invocar la consulta de disponibilidad o el agendamiento. Sin un endpoint para consultar qué médicos existen en la clínica, la interfaz de recepción tendría que "adivinar" los IDs de los profesionales.
  2. La extensión es estrictamente de **sólo lectura (`GET`)**. Las rutas de modificación (`POST`, `PUT`, `DELETE`, asociación de especialidades y servicios) permanecen **100% blindadas y exclusivas para el Administrador de Clínica**.

---

### 6.3. Segunda Extensión Justificada: Consulta de Servicios para Recepción y Médico

- **Situación**: En el PDF original, el catálogo de servicios (RF4) figura bajo la gestión del Administrador de Clínica.
- **Extensión Implementada**: Se permitió la **lectura (GET)** de servicios (`GET /api/servicios` y `GET /api/servicios/:id`) a los roles de **Recepción** y **Profesional de Salud**.
- **Justificación de Negocio y Técnica**:
  1. El flujo de agendamiento de citas (RF9) exige obligatoriamente un `clinicserviceid` para calcular la duración de la cita y validar qué médico está facultado para prestarlo. Recepción no puede agendar una cita sin antes presentarle al paciente el menú de servicios disponibles en la clínica y sus duraciones.
  2. Igualmente, esta extensión es **únicamente de lectura (`GET`)**. La creación, cambio de precios, modificación de duraciones y desactivación de servicios continúan siendo **exclusivas del Administrador de Clínica**.

---

## 7. Mundo de la Caché L2 (Redis 7)

Para satisfacer el requerimiento de alta concurrencia y respuesta inmediata en la consulta de turnos médicos (RF18), MediCitas incorpora una capa de **Caché L2 basada en Redis 7**.

### 7.1. ¿Por qué Redis y exactamente qué datos se almacenan?

La consulta de disponibilidad médica (`consultardisponibilidad` y `consultardisponibilidadservicio`) es una de las operaciones computacionalmente más costosas: requiere calcular las horas de apertura del médico, restar los bloqueos temporales de agenda, restar las citas ya agendadas y particionar el tiempo libre restante en bloques o slots según la duración del servicio.

Para no castigar a PostgreSQL en momentos de alta demanda (ej. cientos de pacientes consultando turnos para mañana):
- Se implementó el patrón **Cache-Aside (Lazy Loading)** en `services/recepcion/src/servicios/disponibilidad_servicio.js`.
- **Estructura de Llaves en Redis**:
  1. Disponibilidad por Profesional:  
     `disp:clinica:<clinicId>:prof:<profId>:fecha:<YYYY-MM-DD>`
  2. Disponibilidad por Servicio:  
     `disp:clinica:<clinicId>:serv:<servId>:fecha:<YYYY-MM-DD>`
- **TTL (Time-To-Live)**: 900 segundos (15 minutos). Si no ocurren cambios, los datos expiran de forma natural.

```mermaid
flowchart TD
    ReqDisp["Consulta GET /api/disponibilidad/profesional?fecha=...&profesionalId=..."] --> CheckRedis{"¿Existe en Redis L2?"}
    CheckRedis -->|Cache HIT| ReturnCached["Retorna JSON desde Redis (Respuesta inmediata < 2ms)"]
    CheckRedis -->|Cache MISS o Redis Caído| QueryPG["Ejecuta consultardisponibilidad en PostgreSQL 17"]
    QueryPG --> StoreRedis["Guarda en Redis L2 (SET con TTL 900s)"]
    StoreRedis --> ReturnFresh["Retorna respuesta al cliente"]
```

---

### 7.2. Política de Invalidación Quirúrgica y Fail-Safe Silencioso

Una caché médica jamás debe mostrar horarios que ya fueron tomados, ni ocultar horarios que quedaron libres tras una cancelación. Por eso, MediCitas aplica **invalidación activa inmediata en tiempo real**:

| Evento de Negocio | Llaves Invalidadas en Redis |
|---|---|
| Cita Reservada (RF9) | `disp:clinica:<id>:prof:<id>:fecha:<fecha>` y `disp:clinica:<id>:serv:*:fecha:<fecha>` |
| Cita Reprogramada (RF10) | Se invalidan tanto la fecha vieja como la fecha nueva |
| Cita Cancelada (RF11) | Se invalida la fecha de la cita para liberar el slot |
| Horario Creado/Modificado (RF5) | `disp:clinica:<id>:prof:<id>:fecha:*` |
| Bloqueo Creado/Modificado (RF6) | Invalida todas las fechas comprendidas dentro del rango del bloqueo |
| Servicio Modificado/Baja (RF4) | `disp:clinica:<id>:serv:<id>:fecha:*` |
| Profesional Desactivado (RF3) | Invalida todas las fechas del profesional y de servicios |

#### Fail-Safe Silencioso (Tolerancia a Fallos):
Si el contenedor de Redis se apaga, se satura o pierde conectividad de red:
- El cliente `ioredis` atrapa el error silenciosamente mediante listeners de advertencia (`console.warn`).
- La función `getCache()` retorna `null`.
- El servicio continúa operando con normalidad consultando directamente a PostgreSQL.
- **El sistema nunca se cae si Redis no está disponible**.

---

### 7.3. Protección de Privacidad y Zonas Horarias

1. **Cero Fuga de Datos Personales en Redis**: En Redis **jamás se guardan nombres de pacientes, números de cédula ni expedientes médicos**. Únicamente se guardan arreglos de horas disponibles (ej. `["08:00", "08:30", "09:00"]`).
2. **Aislamiento por Clínica en la Llave**: Cada llave lleva el prefijo `disp:clinica:<clinicId>:...`. Una clínica jamás puede leer la disponibilidad de otra.
3. **Manejo Estricto de Zonas Horarias**: Las fechas se procesan usando la zona horaria oficial de la clínica (`clinictimezone`) para evitar que el cambio de día UTC desplace los horarios guardados en la caché.
---


---

[← E1-01. Arquitectura y BD](./e1-01-arquitectura-estructura-y-bd.md) | [Índice](../../README.md) | [E1-03. Endpoints, Errores y Decisiones →](./e1-03-endpoints-errores-y-decisiones.md)
