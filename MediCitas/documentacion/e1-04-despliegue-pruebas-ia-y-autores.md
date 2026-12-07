# Etapa 1 — 04. Guía de Despliegue, Video, Pruebas, Declaración de IA y Autores

[← E1-03. Endpoints, Errores y Decisiones](./e1-03-endpoints-errores-y-decisiones.md) | [Índice](../../README.md) | [Etapa 2 — 01. Arquitectura OLAP →](./01-arquitectura-y-entorno.md)

---

## 11. Guía de Despliegue, Configuración y Puesta en Marcha

### Prerrequisitos
- **Docker Desktop** (con soporte para Docker Compose v2) instalado y en ejecución en Windows, Linux o macOS.
- **Node.js 20+** (únicamente si se desean correr pruebas unitarias o scripts de concurrencia directamente en el host).
- Puertos disponibles en la máquina anfitriona: `3000` (Gateway), `5432` (PostgreSQL), `8080` (Keycloak), `6379` (Redis).

---

### Paso 1: Configurar las Variables de Entorno

Copiar el archivo de plantilla `.env.example` como `.env`:

```bash
cp .env.example .env
```

El archivo `.env` contiene la configuración de puertos y credenciales seguras:
```ini
# Gateway
APP_PORT=3000
NODE_ENV=development

# Microservicios
PLATAFORMA_PORT=3001
CLINICA_PORT=3002
RECEPCION_PORT=3003
PROFESIONAL_PORT=3004

# PostgreSQL
DB_HOST=postgres
DB_PORT=5432
DB_NAME=medicitas
DB_USER=medicitas_user
DB_PASSWORD=123456

ADMIN_GENERAL_USER=medicitas_admin_general
ADMIN_CLINICA_USER=medicitas_admin_clinica
RECEPCION_USER=medicitas_recepcion
PROFESIONAL_USER=medicitas_profesional

ADMIN_GENERAL_PASSWORD=general123
ADMIN_CLINICA_PASSWORD=clinica123
RECEPCION_PASSWORD=recepcion123
PROFESIONAL_PASSWORD=profesional123

# Keycloak
KEYCLOAK_PORT=8080
KEYCLOAK_ADMIN=admin
KEYCLOAK_ADMIN_PASSWORD=admin
KEYCLOAK_URL=http://keycloak:8080
KEYCLOAK_REALM=medicitas
KEYCLOAK_CLIENT_ID=medicitas-api

# Redis
REDIS_HOST=redis
REDIS_PORT=6379
REDIS_TTL_SECONDS=900
```

---

### Paso 2: Levantar el Ecosistema Completo con Docker Compose

Ejecutar en la raíz del proyecto:

```bash
docker compose up -d --build
```

#### ¿Qué sucede durante este arranque automático?
1. **PostgreSQL** inicia y ejecuta automáticamente todos los scripts dentro de `BD/` en orden alfabético:
   - `01-creacion.sql`: Crea las 21 tablas y las restricciones GiST.
   - `02-seeding.sql`: Carga catálogos iniciales y datos de prueba.
   - `03` al `11`: Registra todos los Procedimientos Almacenados y Funciones.
   - `12-roles.sql`: Crea los 4 roles de base de datos y revoca accesos directos.
   - `13-usuarios.sh`: Crea los 4 usuarios de conexión con sus passwords y asigna roles.
   - `14-identidad.sql`: Configura la función de resolución de identidad federada.
   - `15-RLS.sql`: Habilita Row-Level Security y configura el rol de seguridad `rol_security`.
2. **Keycloak** arranca, importa automáticamente el realm `keycloak/realm-medicitas.json` y queda listo en el puerto 8080.
3. **Redis** se inicia en modo persistente en el puerto 6379.
4. Los **4 Microservicios Node.js** esperan a que la base de datos y Keycloak estén saludables (`condition: service_healthy`) antes de inicializar sus servidores Express.
5. **Nginx** levanta como Gateway en el puerto 3000 exponiendo el sistema al exterior.

---

### Paso 3: Verificar el Estado de los Contenedores

Verificar que los 7 servicios se encuentren en estado `Up` y `healthy`:

```bash
docker compose ps
```

Probar el Healthcheck del Gateway desde la terminal:

```bash
curl http://localhost:3000/health
```
**Respuesta esperada:**
```json
{"status":"ok","gateway":"healthy"}
```

---

### Paso 4: Ejecutar la Suite de Pruebas

Para correr las pruebas de integración y unitarias automatizadas:

```bash
npm test
```
*Este comando orquesta Jest a través de `scripts/test.js` para validar autenticación, Gateway, endpoints y lógica de negocio (54 pruebas automáticas).*

Para ejecutar demostraciones individuales e interactivas de cada módulo con salidas en consola formateadas a color (concurrencia, healthcheck, RBAC, etc.), consulte la [Sección 12](#12-demostración-en-video-y-guía-integral-de-pruebas).

---

## 12. Demostración en Video y Guía Integral de Pruebas

### 12.1. Video Demostrativo Oficial

Enlace oficial a la grabación audiovisual donde el equipo de ingeniería presenta el despliegue del sistema, la arquitectura perimetral, la seguridad OIDC con Keycloak, el flujo transaccional de citas médicas y la prueba física de concurrencia en PostgreSQL:

> **Enlace al Video de Demostración:** [https://youtu.be/XYKN5GxtedU](https://youtu.be/XYKN5GxtedU)

---

### 12.2. Cronología y Resumen Estructurado del Video

La demostración en video sigue un guion técnico estructurado en 6 bloques cronológicos clave:

| Segmento de Tiempo | Actividad Demostrada | Resumen y Justificación Técnica |
| :---: | :--- | :--- |
| **0:00 – 0:45** | **Levantar MediCitas con Docker Compose y mostrar los servicios activos** | Ejecución de `docker compose up -d` y verificación del estado de salud (`healthy`) de los 7 contenedores del ecosistema: PostgreSQL 17, Keycloak 26, Redis 7, Nginx Gateway y los 4 microservicios en Express. |
| **0:45 –  2:00** | **Autenticarse con Keycloak y consultar disponibilidad** | Solicitud y emisión de token JWT firmado asimétricamente (RS256) mediante el flujo OpenID Connect (OIDC) en Keycloak. Consulta de disponibilidad de citas en tiempo real a través del API Gateway consumiendo la caché L2 de Redis. |
| **2:00 – 4:00** | **Reservar una cita y comprobar que aparece en la agenda** | Solicitud de reserva médica (`POST /api/citas`). Se demuestra la validación de roles, la ejecución del procedimiento almacenado `reservarcita`, el aislamiento multi-tenant por Row-Level Security (`app.clinic_id`), la invalidación quirúrgica de caché en Redis y la verificación inmediata en la agenda del profesional. |
| **4:00 – 6:15** | **Registrar el desenlace de la cita y comprobar su estado** | Transición de ciclo de vida de la cita hacia el estado `atendida` mediante el procedimiento `cambiarestadocita`, confirmando la inmutabilidad de la bitácora de auditoría y la liberación del slot temporal. |
| **6:15 – 8:45** | **Ejecutar la prueba de concurrencia y explicar por qué solo una reserva debe tener éxito** | Disparo simultáneo en el mismo milisegundo (`Promise.all`) de dos reservas para dos pacientes distintos compitiendo por exactamente el mismo espacio médico. Se evidencia cómo una obtiene `HTTP 201 Created` y la otra es rechazada con `HTTP 409 Conflict`. Se explica detalladamente por qué la garantía reside en el motor relacional mediante la restricción `EXCLUDE USING gist`, que evalúa el rango temporal `[fechaHora, fechaHora + duracion]` impidiendo físicamente el overbooking (Invariantes I1 e I2). |
| **8:45 – 10:15** | **Mostrar resultados y cerrar la demostración** | Exhibición de los resultados en consola con métricas de latencia de red, confirmación de cero sobre-reservas y conclusiones sobre la robustez transaccional ACID y la arquitectura Zero-Trust de MediCitas. |

---

### 12.3. Arquitectura y Archivos de la Suite de Pruebas (`pruebas/`)

Para asegurar la confiabilidad total del sistema sin duplicidad de carpetas, todas las pruebas se encuentran organizadas bajo el directorio `pruebas/` soportando dos modalidades complementarias:

1. **Modo Automatizado con Jest (`*.test.js`)**: Diseñado para integración continua y validación masiva. Ejecuta 54 casos de prueba distribuidos en 10 suites asistidas por un reporter personalizado (`reporter.js`).
2. **Modo Interactivo Standalone (`*.js`)**: Scripts independientes que se ejecutan directamente con `node` o `npm run`. No requieren banderas complejas de Jest y utilizan un helper de formateo visual (`helpers/format.js`) que despliega banners ANSI, badges con códigos HTTP a color, tiempos de respuesta en milisegundos y payloads JSON reales formateados.

#### Archivos Implementados:
- **`pruebas/helpers/format.js`**: Módulo de presentación en consola. Provee funciones para banners enmarcados en cian, badges con fondo a color (`HTTP 200/201` en verde, `HTTP 409` en amarillo, `HTTP 401/403` en magenta, `HTTP 400` en rojo), impresión de JSON indentado, cálculo de latencias y tarjetas de resumen final.
- **`pruebas/helpers/auth.js`**: Cliente OIDC que se comunica directamente con el endpoint de tokens de Keycloak (`/realms/medicitas/protocol/openid-connect/token`) para autenticar los distintos roles del sistema (`12345`).
- **`pruebas/reporter.js`**: Reporter personalizado para Jest que sustituye la salida cruda por tablas estructuradas con duración por caso y resumen consolidado.
- **`pruebas/integracion/*.js`**: Scripts demostrativos para cada aspecto de integración (Gateway, Autenticación/RBAC, Aislamiento RLS, Invariantes y Concurrencia).
- **`pruebas/unitarias/*.js`**: Scripts demostrativos para cada servicio de dominio con mocks de repositorios y Redis para ejecución instantánea sin efectos secundarios.

---

### 12.4. Comportamiento y Salida Visual en Consola

Cada script interactivo ejecuta el caso, valida las aserciones en tiempo real y produce una salida estructurada y visual.

Por ejemplo, al ejecutar la prueba de concurrencia:

```text
╔════════════════════════════════════════════════════════════════════╗
║         PRUEBA DE INTEGRACIÓN: CONCURRENCIA Y OVERBOOKING          ║
║           Demostración de Exclusión en PostgreSQL (GIST)           ║
╚════════════════════════════════════════════════════════════════════╝

1. Autenticando usuarios en Keycloak...
   ✔ Recepción (luis-mora) Token JWT emitido (126ms)
   ✔ Admin Clínica (ana-solis) Token JWT emitido

2. Consultando catálogo y disponibilidad médica...
   → Profesional seleccionado: Dra. María Rojas (Licencia: med-cr-001)
   → Servicio a reservar: consulta general (30 min)
   → Pacientes en competencia: Paciente 3 vs Paciente 6
   → Espacio libre encontrado para competir: 2027-02-12T16:00:00.000Z

3. Disparando DOS reservas simultáneas en el mismo milisegundo (Promise.all)...

══════════════════════════ RESPUESTAS DEL SERVIDOR ══════════════════════════

   Petición A (Recepción - Paciente 3):  HTTP 409 CONFLICT 
     {
       "status": "error",
       "message": "El espacio solicitado no está disponible o ya fue reservado."
     }

   Petición B (Admin Clínica - Paciente 6):  HTTP 201 OK 
     {
       "pacienteId": 6,
       "profesionalId": 5,
       "servicioId": 2,
       "fechaHora": "2027-02-12T16:00:00.000Z",
       "estado": "reservada"
     }

╔════════════════════════════════════════════════════════════════════╗
║  ✔ RESTRICCIÓN DE CONCURRENCIA VERIFICADA CON ÉXITO                ║
╠════════════════════════════════════════════════════════════════════╣
║  • Tiempo de resolución concurrente: 27ms
║  • Exactamente 1 cita fue concedida (HTTP 201 Created) persistida en PostgreSQL.
║  • La otra petición fue bloqueada en el índice GIST (HTTP 409 Conflict).
║  • Invariantes I1 e I2 verificadas: 0 citas duplicadas (Overbooking IMPOSIBLE).
╚════════════════════════════════════════════════════════════════════╝
```

---

### 12.5. Comandos de Ejecución (Global y Uno a Uno)

Desde el directorio raíz de `MediCitas`:

#### A. Suite Completa Automatizada
Para correr las 54 pruebas unitarias y de integración de una sola vez:
```bash
npm test
```

#### B. Pruebas de Integración (Requieren Docker activo)
Prueban el flujo de extremo a extremo a través de Nginx, Keycloak, Express y PostgreSQL:

| Prueba | Comando directo Node | Comando npm alternativo | Qué verifica |
| :--- | :--- | :--- | :--- |
| **Concurrencia (Overbooking)**  | `node pruebas/integracion/concurrencia.js` | `npm run test:concurrencia` | 2 reservas simultáneas; 1 gana (201), 1 se rechaza (409) vía GIST EXCLUDE. |
| **API Gateway** | `node pruebas/integracion/gateway.js` | `npm run test:gateway` | Healthcheck `/health` en puerto 3000 y latencia del proxy perimetral Nginx. |
| **Autenticación y RBAC** | `node pruebas/integracion/auth.js` | `npm run test:auth` | Emisión JWT de los 4 roles en Keycloak y bloqueo por roles en `/api/usuarios`. |
| **Aislamiento Multi-Tenant** | `node pruebas/integracion/aislamiento.js` | `npm run test:aislamiento` | Row Level Security (RLS) bloquea lecturas y escrituras cruzadas entre clínicas. |
| **Invariantes del Sistema** | `node pruebas/integracion/invariantes.js` | `npm run test:invariantes` | Comprobación de invariantes I1 a I8 (duración, liberación y caché Redis). |

#### C. Pruebas Unitarias (Ejecución Instantánea en Aislamiento)
Validan la lógica de negocio pura mediante mocks de repositorios y Redis, sin requerir contenedores activos:

| Prueba | Comando directo Node | Comando npm alternativo | Qué verifica |
| :--- | :--- | :--- | :--- |
| **Gestión de Usuarios** | `node pruebas/unitarias/usuarios.js` | `npm run test:usuarios` | Validación de datos, asignación de roles [2, 3, 4] y baja lógica. |
| **Servicio de Clínicas** | `node pruebas/unitarias/clinicas.js` | `npm run test:clinicas` | Sanitización de espacios en blanco (`trim`), validación de nombres y sedes. |
| **Horarios y Bloqueos** | `node pruebas/unitarias/agenda.js` | `npm run test:agenda` | Horarios semanales, rechazo de rangos invertidos e ingreso de bloqueos. |
| **Servicios y Médicos** | `node pruebas/unitarias/servicios-profesionales.js` | `npm run test:servicios` | Duración obligatoria > 0, asignación de licencias y compatibilidad de especialidades. |
| **Ciclo de Vida de Citas** | `node pruebas/unitarias/citas.js` | `npm run test:citas` | Flujo de agendamiento, rechazo de datos inválidos, reprogramación y desenlaces. |

---

## 13. Declaración sobre el Uso de Herramientas de Inteligencia Artificial

En cumplimiento con los más altos estándares de integridad académica, transparencia profesional y ética en la ingeniería de software, se declara de manera explícita el alcance y la naturaleza del uso de herramientas basadas en Inteligencia Artificial durante el ciclo de vida del proyecto **MediCitas**:

1. **Rol Estrictamente Auxiliar y de Aceleración:**  
   Las herramientas de Inteligencia Artificial se emplearon únicamente como asistentes para la investigación técnica preliminar, consulta de sintaxis específica y la generación acelerada de código base repetitivo y documentación de soporte.

2. **Supervisión, Depuración y Criterio Técnico Obligatorio:**  
   Ninguna línea de código fuente, consulta SQL, procedimiento almacenado en PL/pgSQL, política de seguridad o prueba de integración generada o sugerida por herramientas de IA fue incorporada al repositorio de forma automática o desatendida. Todo el material pasó por un exhaustivo proceso de revisión de código, reestructuración profunda, pruebas y verificación minuciosa bajo el criterio técnico e ingenieril de los integrantes del equipo.

3. **Autoría Intelectual y Decisiones Arquitectónicas Exclusivas del Equipo Humano:**  
   La totalidad de las decisiones estratégicas, principios de diseño y modelado de ingeniería corresponden **exclusivamente a los miembros del grupo de trabajo**. Esto comprende, de forma fundamental:
   - El diseño del modelo relacional normalizado y sus 21 tablas relacionales.
   - El principio rector de cero SQL directo desde el backend mediante Procedimientos Almacenados y Funciones en PostgreSQL 17.
   - La modelación física de la restricción de exclusión temporal (`EXCLUDE USING gist`) para erradicar matemáticamente el *overbooking*.
   - La arquitectura de aislamiento multi-tenant forzada a nivel de motor mediante *Row-Level Security* (RLS) y `app.clinic_id`.
   - La topología de microservicios desacoplados con autenticación federada OIDC en Keycloak.
   - La estrategia de invalidación quirúrgica de caché L2 en Redis y la formulación formal de las 8 invariantes del sistema.

4. **Conclusión Ética:**  
   La Inteligencia Artificial fungió como una herramienta de apoyo para aligerar la carga operativa y optimizar los tiempos de desarrollo, pero en ningún momento reemplazó el rol de los ingenieros, no tomó decisiones de diseño ni asumió la autoría del sistema. El control conceptual, analítico y técnico permaneció en todo momento bajo la plena responsabilidad y supervisión de los integrantes del equipo.

---

## 14. Autores y Créditos del Proyecto

Este proyecto fue desarrollado para el curso de **Bases de Datos 2** por el equipo de ingeniería:

- **Andrés Campos Montero** (Andr3s_Camp0s / andrescamposm2007@gmail.com)
- **Sebastián Aguilar Villalobos** (aguilarvss / sebastianaguilar1407@gmail.com)
- **Xavier Céspedes Alvarado** (Spicezb / xaviccr@gmail.com)

---

[← E1-03. Endpoints, Errores y Decisiones](./e1-03-endpoints-errores-y-decisiones.md) | [Índice](../../README.md) | [Etapa 2 — 01. Arquitectura OLAP →](./01-arquitectura-y-entorno.md)
