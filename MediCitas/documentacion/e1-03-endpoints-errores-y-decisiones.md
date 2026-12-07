# Etapa 1 — 03. Catálogo de Endpoints, Estándar de Errores y Decisiones de Diseño

[← E1-02. Seguridad, Permisos y Redis](./e1-02-seguridad-permisos-y-redis.md) | [Índice](../../README.md) | [E1-04. Despliegue, Pruebas, IA y Autores →](./e1-04-despliegue-pruebas-ia-y-autores.md)

---

## 8. Catálogo Completo de Rutas y Microservicios (Endpoints)

El Gateway Nginx expone un único punto de entrada en el puerto 3000 (`http://localhost:3000`), resolviendo el enrutamiento de dos formas complementarias:
1. **Rutas por prefijo de actor**: `/api/plataforma/...`, `/api/admin/...`, `/api/recepcion/...`, `/api/profesional/...`.
2. **Rutas directas de recurso**: `/api/clinicas`, `/api/usuarios`, `/api/servicios`, `/api/profesionales`, `/api/horarios`, `/api/bloqueos`, `/api/auditoria`, `/api/pacientes`, `/api/citas`, `/api/disponibilidad`, `/api/notas`, `/api/mi-agenda`.

Todas las rutas a continuación exigen el encabezado `Authorization: Bearer <JWT>` (salvo `/health`).

---

### 8.1. API Gateway (Nginx) y Healthcheck
- **`GET /health`**
  - **Acceso**: Público (sin autenticación).
  - **Respuesta 200**: `{"status": "ok", "gateway": "healthy"}`.

---

### 8.2. Microservicio `admin-plataforma` (Puerto 3001)
*Conectado a PostgreSQL como `medicitas_admin_general` (`rol_admin_general`).*

| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `GET` | `/api/clinicas` | `administrador de plataforma` | `public.consultarclinicas` | Lista todas las clínicas registradas en el sistema. |
| `POST` | `/api/clinicas` | `administrador de plataforma` | `public.crearclinica` | Crea una nueva clínica y a su administrador inicial. |

---

### 8.3. Microservicio `admin-clinica` (Puerto 3002)
*Conectado a PostgreSQL como `medicitas_admin_clinica` (`rol_admin_clinica`).*

#### Módulo de Usuarios de Clínica (RF2)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `GET` | `/api/usuarios` | `administrador de clínica` | `consultarusuarios` | Lista todos los usuarios pertenecientes a la clínica. |
| `POST` | `/api/usuarios` | `administrador de clínica` | `crearusuario` | Da de alta a un usuario local (médico, recepcionista o admin). |
| `PUT` | `/api/usuarios/:id/rol` | `administrador de clínica` | `cambiarrolusuario` | Modifica el rol de un usuario existente en la clínica. |
| `DELETE`| `/api/usuarios/:id` | `administrador de clínica` | `desactivarusuario` | Baja lógica de un usuario (no permite desactivar al admin principal). |

#### Módulo de Profesionales y Especialidades (RF3)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `GET` | `/api/profesionales` | `adm. clínica`, `recepción`, `médico` | `consultarprofesionales` | Lista los profesionales de la clínica y sus especialidades. |
| `GET` | `/api/profesionales/:id` | `adm. clínica`, `recepción`, `médico` | `consultarprofesionales` | Consulta los datos detallados de un profesional específico. |
| `GET` | `/api/profesionales/:id/servicios` | `adm. clínica`, `recepción`, `médico` | `consultarserviciosprofesional` | Lista los servicios médicos que brinda el profesional. |
| `POST` | `/api/profesionales` | `administrador de clínica` | `crearprofesional` | Registra a un profesional en la clínica con su licencia médica. |
| `POST` | `/api/profesionales/:id/servicios` | `administrador de clínica` | `asignarservicioprofesional` | Habilita un servicio al profesional (valida compatibilidad de especialidad). |
| `PUT` | `/api/profesionales/:id` | `administrador de clínica` | `actualizarprofesional` / `actualizarprofesionalespecialidades` | Actualiza licencia, estado o especialidades del médico. |
| `DELETE`| `/api/profesionales/:id` | `administrador de clínica` | `actualizarprofesional` | Baja lógica del profesional (valida que no tenga citas futuras pendientes). |

#### Módulo de Catálogo de Servicios Médicos (RF4)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `GET` | `/api/servicios` | `adm. clínica`, `recepción`, `médico` | `consultarservicios` | Lista todos los servicios médicos ofrecidos en la clínica. |
| `GET` | `/api/servicios/:id` | `adm. clínica`, `recepción`, `médico` | `consultarservicios` | Consulta el detalle y duración de un servicio en particular. |
| `POST` | `/api/servicios` | `administrador de clínica` | `crearservicio` | Registra un nuevo servicio con su duración y especialidad requerida. |
| `PUT` | `/api/servicios/:id` | `administrador de clínica` | `actualizarservicio` | Modifica la duración o estado activo de un servicio. |
| `DELETE`| `/api/servicios/:id` | `administrador de clínica` | `actualizarservicio` | Da de baja lógica un servicio médico de la clínica. |

#### Módulo de Horarios Semanales (RF5)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `GET` | `/api/horarios` | `adm. clínica`, `recepción`, `médico` | `consultarhorarios` | Consulta las jornadas semanales configuradas. |
| `GET` | `/api/horarios/:id` | `adm. clínica`, `recepción`, `médico` | `consultarhorarios` | Consulta el detalle de una jornada semanal por ID. |
| `POST` | `/api/horarios` | `administrador de clínica`, `médico` | `crearhorario` | Crea una jornada semanal recurrente (el médico solo para sí mismo). |
| `PUT` | `/api/horarios/:id` | `administrador de clínica`, `médico` | `actualizarhorario` | Modifica una jornada semanal existente (valida no traslape vía GiST). |
| `DELETE`| `/api/horarios/:id` | `administrador de clínica`, `médico` | `actualizarhorario` | Desactiva una jornada semanal de la agenda. |

#### Módulo de Bloqueos de Agenda (RF6)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `GET` | `/api/bloqueos` | `adm. clínica`, `recepción`, `médico` | `consultarbloqueos` | Lista los bloqueos temporales de agenda activos. |
| `GET` | `/api/bloqueos/:id` | `adm. clínica`, `recepción`, `médico` | `consultarbloqueos` | Consulta el detalle de un bloqueo temporal por ID. |
| `POST` | `/api/bloqueos` | `administrador de clínica`, `médico` | `crearbloqueo` | Registra un bloqueo de agenda verificando que no existan citas pactadas. |
| `PUT` | `/api/bloqueos/:id` | `administrador de clínica`, `médico` | `actualizarbloqueo` | Modifica las fechas o motivo de un bloqueo temporal. |
| `DELETE`| `/api/bloqueos/:id` | `administrador de clínica`, `médico` | `actualizarbloqueo` | Cancela o desactiva un bloqueo temporal liberando los slots. |

#### Módulo de Auditoría (RF17)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `GET` | `/api/auditoria` | `administrador de clínica` | `consultarlogs` | Consulta los registros de auditoría de la clínica con filtros avanzados. |

---

### 8.4. Microservicio `recepcion` (Puerto 3003)
*Conectado a PostgreSQL como `medicitas_recepcion` (`rol_recepcion`). Integra Redis L2.*

#### Módulo de Pacientes (RF7)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `GET` | `/api/pacientes` | `adm. clínica`, `recepción`, `médico` | `consultarpacientes` | Busca pacientes en la clínica por nombre o identificación. |
| `GET` | `/api/pacientes/:id` | `adm. clínica`, `recepción`, `médico` | `consultarpacientes` | Consulta el detalle del paciente por ID. |
| `POST` | `/api/pacientes` | `recepción`, `administrador de clínica` | `crearpaciente` | Registra un nuevo paciente en la clínica. |
| `PUT` | `/api/pacientes/:id` | `recepción`, `administrador de clínica` | `actualizarpaciente` | Actualiza datos personales o de contacto del paciente. |

#### Módulo de Consulta de Disponibilidad (RF8 + RF18 - Caché L2)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `GET` | `/api/disponibilidad/profesional` | `adm. clínica`, `recepción`, `médico` | `consultardisponibilidad` | Retorna los slots libres de un médico en una fecha (con soporte de Redis). |
| `GET` | `/api/disponibilidad/servicio` | `adm. clínica`, `recepción`, `médico` | `consultardisponibilidadservicio` | Retorna la disponibilidad consolidada de todos los médicos para un servicio. |

#### Módulo de Gestión de Citas y Agendas (RF9, RF10, RF11, RF13, RF20, RF21)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `POST` | `/api/citas` | `recepción`, `administrador de clínica` | `reservarcita` | Agenda una cita médica (control de colisión física e invalida Redis). |
| `PUT` | `/api/citas/:id/reprogramar`| `recepción`, `administrador de clínica` | `reprogramarcita` | Reprograma fecha/hora o servicio de una cita vigente (invalida Redis). |
| `PUT` | `/api/citas/:id/cancelar` | `recepción`, `administrador de clínica` | `cambiarestadocita` | Cancela una cita registrando el motivo e invalidando la caché. |
| `PUT` | `/api/citas/:id/desenlace`| `médico`, `recepción`, `adm. clínica` | `cambiarestadocita` | Registra desenlace excepcional de citas pasadas no resueltas (RF13). |
| `GET` | `/api/citas/agenda` | `adm. clínica`, `recepción`, `médico` | `consultaragenda` | Consulta la agenda del día (el médico solo ve la suya). |
| `GET` | `/api/citas/paciente/:id` | `adm. clínica`, `recepción`, `médico` | `consultarcitaspaciente`| Historial cronológico de citas del paciente en la clínica. |
| `GET` | `/api/citas/conteo` | `recepción`, `administrador de clínica` | `contarcitasporestado` | Reporte consolidado de conteo de citas por estado en un rango de fechas. |

---

### 8.5. Microservicio `profesional` (Puerto 3004)
*Conectado a PostgreSQL como `medicitas_profesional` (`rol_profesional`).*

#### Módulo de Agenda y Desenlace Médico (RF12, RF16, RF20)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `GET` | `/api/mi-agenda` | `profesional de salud` | `consultaragenda` | Consulta la agenda del día exclusivamente para el médico autenticado. |
| `GET` | `/api/mi-agenda/horarios` | `profesional de salud` | `consultarhorarios` | Consulta las jornadas semanales propias del médico autenticado. |
| `PUT` | `/api/mi-agenda/citas/:id/desenlace` | `profesional de salud` | `cambiarestadocita` | Marca la cita propia como `atendida` o `ausente` una vez llegada la hora. |
| `GET` | `/api/mi-agenda/pacientes/:id/historial` | `profesional de salud` | `consultarcitaspaciente` | Consulta el historial médico y de citas de un paciente. |

#### Módulo de Notas Clínicas (RF14, RF15)
| Método | Endpoint | Roles Permitidos | Procedimiento / Función BD | Descripción |
|---|---|---|---|---|
| `POST` | `/api/notas` | `profesional de salud` | `crearnota` | Registra la nota clínica de una cita atendida (relación 1:1 estricta). |
| `GET` | `/api/notas/:citaId` | `profesional de salud` | `consultarnota` | Consulta la nota médica de una cita atendida. |
| `PUT` | `/api/notas/:id` | `profesional de salud` | `actualizarnota` | Permite al médico autor corregir o ampliar su nota clínica. |
---

## 9. Estándar Global de Respuestas y Manejo de Errores

Todos los microservicios de MediCitas siguen un **contrato de respuesta JSON uniforme y predecible**, tanto para respuestas exitosas como para cualquier tipo de error o condición de excepción.

### 9.1. Formato Universal de Error

Cualquier error devuelto por el sistema (ya sea generado por el Gateway, por el middleware de autenticación, por validaciones de negocio o por la base de datos) tiene la siguiente estructura estricta:

```json
{
  "status": "error",
  "message": "Descripción clara, comprensible y con punto final."
}
```

### 9.2. Semántica de Códigos HTTP Implementada

| Código HTTP | Significado | Ejemplos de Casos de Uso en MediCitas |
|---|---|---|
| **`200 OK`** | Operación de consulta o modificación exitosa. | `GET /api/citas/agenda`, `PUT /api/servicios/1`, `DELETE /api/bloqueos/5`. |
| **`201 Created`** | Creación exitosa de un nuevo recurso. | `POST /api/citas` (cita creada), `POST /api/pacientes`, `POST /api/notas`. |
| **`400 Bad Request`** | Parámetros obligatorios faltantes, formato inválido o JSON mal formado. | JSON mal formado en body (`Entrada mal formada.`), rango de fechas invertido en reportes, especialidades inválidas, registrar desenlace antes de la hora pactada. |
| **`401 Unauthorized`** | Token ausente, alterado, expirado o con firma RS256 inválida. | Token no enviado en cabecera `Authorization`, token vencido emitido por Keycloak. |
| **`403 Forbidden`** | El usuario está autenticado pero no tiene permisos para realizar la acción. | Rol no autorizado según RBAC, intentar ver agendas de otro médico, intentar crear clínicas sin ser admin de plataforma, usuario inactivo o clínica suspendida. |
| **`404 Not Found`** | Recurso no encontrado o ruta inexistente en el servidor. | Ruta HTTP inexistente (`Ruta no encontrada.`), paciente o médico no encontrado en la clínica, servicio inexistente, cita no encontrada. |
| **`409 Conflict`** | Conflicto de estado o colisión física de concurrencia. | Cita ya reservada por otro usuario (`23P01`), bloqueo que colisiona con otro existente, cédula o email duplicado (`23505`), intentar desactivar un médico con citas futuras pendientes, nota clínica ya creada para esa cita. |
| **`500 Internal Server Error`** | Error no controlado o caída física inesperada del motor. | Falla de conexión catastrófica a PostgreSQL, bug de ejecución no contemplado. Los 4 microservicios capturan los errores y retornan `{ "status": "error", "message": "Error interno del servidor." }`. |

---

## 10. Justificación de Decisiones Tecnológicas y de Diseño

Durante el diseño e implementación de MediCitas se tomaron decisiones de ingeniería deliberadas, orientadas a garantizar robustez, mantenibilidad y defensa técnica:

### 1. ¿Por qué PostgreSQL 17 con Procedimientos Almacenados y no un ORM como Prisma o TypeORM?
- **Justificación**: En sistemas de salud y agendamiento crítico, los ORMs tradicionales generan consultas lentas de múltiples `JOINs`, son susceptibles a desajustes de esquema y no pueden manejar bloqueos físicos de tiempo con la precisión requerida.  
  PostgreSQL 17 ofrece soporte nativo para **rangos temporales (`tstzrange`)**, **índices GiST** y **Row-Level Security (RLS)** a nivel de motor. Al delegar toda la lógica a Procedimientos Almacenados con `SECURITY DEFINER`, el rendimiento es máximo, el código del backend es ultraligero y la seguridad es absoluta.

### 2. ¿Por qué Nginx como API Gateway perimetral?
- **Justificación**: Centraliza la entrada en el puerto 3000, abstrae la topología interna de red de Docker (los clientes nunca conocen los puertos privados 3001-3004 de los microservicios), realiza reescritura de URLs transparente y provee un punto único de terminación HTTP y monitoreo de salud (`/health`).

### 3. ¿Por qué Keycloak con flujo OIDC y tokens RS256?
- **Justificación**: Evita reinventar la rueda del almacenamiento seguro de contraseñas (hashing, salting, fuerza bruta). Keycloak es el estándar de la industria en autenticación empresarial de código abierto. La firma asimétrica **RS256** permite que cualquier microservicio valide la autenticidad del token usando únicamente la clave pública de Keycloak, sin compartir secretos simétricos en variables de entorno.

### 4. ¿Por qué resolución de contexto local en PostgreSQL tras validar el JWT?
- **Justificación**: Resuelve el problema clásico de la revocación de tokens JWT. Si un administrador de clínica despide a un recepcionista a las 10:00 AM, su token JWT aún sería válido por los próximos 15 minutos en un sistema ingenuo. Al consultar `obtenercontextousuario` en cada petición, la baja es **inmediata**: a las 10:01 AM su petición es rechazada porque la base de datos detecta `isactive = FALSE`.

### 5. ¿Por qué Redis 7 en modo Cache-Aside y con invalidación quirúrgica?
- **Justificación**: Las consultas de disponibilidad son las más frecuentes (hasta un 90% del tráfico en portales médicos). Cachear estas respuestas reduce la carga en PostgreSQL en más de un 80%. Sin embargo, una caché desincronizada provocaría citas duplicadas; la invalidación activa e inmediata ante cualquier reserva, cancelación o cambio de horario asegura que la información sea siempre fidedigna.

### 6. ¿Por qué 4 usuarios de conexión en la base de datos en lugar de uno solo?
- **Justificación**: Aplica el **Principio de Menor Privilegio**. Si un atacante lograra vulnerar el microservicio de `recepción`, el usuario de base de datos con el que está conectado (`medicitas_recepcion`) **no tiene permisos para crear usuarios, ni modificar servicios, ni crear clínicas, ni consultar auditorías**. El daño queda estrictamente contenido dentro de su propio perímetro.

---


---

[← E1-02. Seguridad, Permisos y Redis](./e1-02-seguridad-permisos-y-redis.md) | [Índice](../../README.md) | [E1-04. Despliegue, Pruebas, IA y Autores →](./e1-04-despliegue-pruebas-ia-y-autores.md)
