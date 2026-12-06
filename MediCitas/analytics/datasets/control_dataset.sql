-- ============================================================================
-- CONJUNTO PEQUEÑO DE CONTROL REPRODUCIBLE (SECCIÓN 4, CA3, CA5, CA6, SCD2)
-- ============================================================================
-- Propósito: Conjunto mínimo 100% verificable manualmente (sin PII) en un
-- esquema aislado `control_dataset` para no contaminar el OLTP operativo.
--
-- Cubre todos los casos obligatorios de la especificación:
--   - 3 clínicas, 3 especialidades, 4 profesionales, 3 servicios
--   - 3 meses con datos (2026-10, 2026-11, 2026-12) + 1 mes vacío (2026-09)
--   - Todos los 5 estados: reservada, atendida, ausente, cancelada, reprogramada
--   - Reprogramación con vínculo previous_appointment_id (103 -> 104)
--   - Duplicado exacto (201) y versión atrasada (201 v1 vs v2)
--   - 2 registros inválidos para cuarentena (901 y 902)
--   - Cambio de especialidad SCD Tipo 2 (Prof 1: medicina general -> cardiología)
--   - Denominadores nulos (Clínica 3, 2026-12)
-- ============================================================================

CREATE SCHEMA IF NOT EXISTS control_dataset;

DROP TABLE IF EXISTS control_dataset.raw_appointments;
DROP TABLE IF EXISTS control_dataset.dim_professionals_lote2;
DROP TABLE IF EXISTS control_dataset.dim_professionals_lote1;
DROP TABLE IF EXISTS control_dataset.dim_services;
DROP TABLE IF EXISTS control_dataset.dim_clinics;

CREATE TABLE control_dataset.dim_clinics (
    clinic_id       INT PRIMARY KEY,
    clinic_name     VARCHAR(100) NOT NULL,
    clinic_timezone VARCHAR(50) NOT NULL,
    is_active       BOOLEAN NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL
);

CREATE TABLE control_dataset.dim_services (
    clinic_id        INT NOT NULL,
    clinic_service_id INT NOT NULL,
    service_id       INT NOT NULL,
    service_name     VARCHAR(50) NOT NULL,
    specialty_id     INT NOT NULL,
    specialty_name   VARCHAR(50) NOT NULL,
    duration_minutes INT NOT NULL,
    is_active        BOOLEAN NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL,
    updated_at       TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (clinic_id, clinic_service_id)
);

CREATE TABLE control_dataset.dim_professionals_lote1 (
    clinic_id              INT NOT NULL,
    clinic_professional_id INT NOT NULL,
    professional_id        INT NOT NULL,
    license_id             VARCHAR(15) NOT NULL,
    professional_name      TEXT NOT NULL,
    primary_specialty_id   INT NOT NULL,
    primary_specialty_name VARCHAR(50) NOT NULL,
    is_active              BOOLEAN NOT NULL,
    created_at             TIMESTAMPTZ NOT NULL,
    updated_at             TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (clinic_id, clinic_professional_id)
);

CREATE TABLE control_dataset.dim_professionals_lote2 (
    LIKE control_dataset.dim_professionals_lote1 INCLUDING ALL
);

-- Sin PK ni CHECKs intencionalmente para alojar duplicados, versiones atrasadas e inválidos
CREATE TABLE control_dataset.raw_appointments (
    batch_num               INT NOT NULL,
    clinic_id               INT,
    appointment_id          INT,
    previous_appointment_id INT,
    clinic_professional_id  INT,
    clinic_service_id       INT,
    appointment_status_id   INT,
    status_name             VARCHAR(30),
    scheduled_start_at      TIMESTAMPTZ,
    scheduled_end_at        TIMESTAMPTZ,
    created_at              TIMESTAMPTZ,
    updated_at              TIMESTAMPTZ,
    version                 INT,
    is_blocked              BOOLEAN,
    clinic_timezone         VARCHAR(50)
);

-- 1. Clínicas (3 clínicas)
INSERT INTO control_dataset.dim_clinics VALUES
(1, 'clínica central', 'America/Costa_Rica', TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
(2, 'clínica del este', 'America/Costa_Rica', TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
(3, 'clínica del norte', 'America/Costa_Rica', TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');

-- 2. Servicios (3 especialidades)
INSERT INTO control_dataset.dim_services VALUES
(1, 11, 1, 'consulta general', 1, 'medicina general', 30, TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
(2, 21, 2, 'consulta pediatría', 2, 'pediatría', 40, TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
(3, 31, 3, 'consulta cardiología', 3, 'cardiología', 45, TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');

-- 3. Profesionales Lote 1 (antes del cambio SCD Tipo 2)
INSERT INTO control_dataset.dim_professionals_lote1 VALUES
(1, 10, 1, 'MED-CTL-01', 'dra. maría rojas', 1, 'medicina general', TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
(2, 20, 2, 'MED-CTL-02', 'dr. carlos vega', 2, 'pediatría', TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
(3, 30, 3, 'MED-CTL-03', 'dra. laura jiménez', 3, 'cardiología', TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
(3, 31, 4, 'MED-CTL-04', 'dr. diego salas', 3, 'cardiología', TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');

-- 4. Profesionales Lote 2 (SCD Tipo 2: dra. maría rojas cambia de medicina general -> cardiología el 2026-11-01)
INSERT INTO control_dataset.dim_professionals_lote2 VALUES
(1, 10, 1, 'MED-CTL-01', 'dra. maría rojas', 3, 'cardiología', TRUE, '2026-01-01T00:00:00Z', '2026-11-01T00:00:00Z'),
(2, 20, 2, 'MED-CTL-02', 'dr. carlos vega', 2, 'pediatría', TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
(3, 30, 3, 'MED-CTL-03', 'dra. laura jiménez', 3, 'cardiología', TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
(3, 31, 4, 'MED-CTL-04', 'dr. diego salas', 3, 'cardiología', TRUE, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');

-- 5. Citas del Conjunto Pequeño de Control
-- LOTE 1 (2026-10: Clínica 1 antes del cambio SCD2)
INSERT INTO control_dataset.raw_appointments VALUES
-- 101: atendida, anticipación = 24h
(1, 1, 101, NULL, 10, 11, 2, 'atendida',     '2026-10-02T14:00:00Z', '2026-10-02T14:30:00Z', '2026-10-01T14:00:00Z', '2026-10-02T14:40:00Z', 2, FALSE, 'America/Costa_Rica'),
-- 102: ausente, anticipación = 48h
(1, 1, 102, NULL, 10, 11, 3, 'ausente',      '2026-10-04T14:00:00Z', '2026-10-04T14:30:00Z', '2026-10-02T14:00:00Z', '2026-10-04T14:40:00Z', 2, FALSE, 'America/Costa_Rica'),
-- 103: reprogramada (original, excluida de cancelación y anticipación)
(1, 1, 103, NULL, 10, 11, 5, 'reprogramada', '2026-10-05T14:00:00Z', '2026-10-05T14:30:00Z', '2026-10-03T14:00:00Z', '2026-10-04T14:00:00Z', 2, FALSE, 'America/Costa_Rica'),
-- 104: nueva cita originada por reprogramación de 103 (atendida, usa su propia created_at -> 48h)
(1, 1, 104, 103,  10, 11, 2, 'atendida',     '2026-10-06T14:00:00Z', '2026-10-06T14:30:00Z', '2026-10-04T14:00:00Z', '2026-10-06T14:40:00Z', 2, FALSE, 'America/Costa_Rica'),
-- 105: cancelada, anticipación = 24h
(1, 1, 105, NULL, 10, 11, 4, 'cancelada',    '2026-10-06T16:00:00Z', '2026-10-06T16:30:00Z', '2026-10-05T16:00:00Z', '2026-10-06T12:00:00Z', 2, FALSE, 'America/Costa_Rica'),

-- LOTE 2 (2026-11 y 2026-12: post-SCD2, duplicado, versión atrasada, cuarentena y denominadores nulos)
-- 106 y 107: Clínica 1 POSTERIOR al cambio SCD2 (deben asociarse a versión 2 'cardiología')
(2, 1, 106, NULL, 10, 11, 2, 'atendida',     '2026-11-03T14:00:00Z', '2026-11-03T14:30:00Z', '2026-11-02T14:00:00Z', '2026-11-03T14:40:00Z', 2, FALSE, 'America/Costa_Rica'),
(2, 1, 107, NULL, 10, 11, 1, 'reservada',    '2026-11-05T14:00:00Z', '2026-11-05T14:30:00Z', '2026-11-03T14:00:00Z', '2026-11-03T14:00:00Z', 1, FALSE, 'America/Costa_Rica'),

-- 201: Clínica 2 cancelada (v2) + DUPLICADO exacto + VERSIÓN ATRASADA (v1 reservada -> no debe revertir)
(2, 2, 201, NULL, 20, 21, 4, 'cancelada',    '2026-11-06T14:00:00Z', '2026-11-06T14:40:00Z', '2026-11-05T14:00:00Z', '2026-11-06T10:00:00Z', 2, FALSE, 'America/Costa_Rica'),
(2, 2, 201, NULL, 20, 21, 4, 'cancelada',    '2026-11-06T14:00:00Z', '2026-11-06T14:40:00Z', '2026-11-05T14:00:00Z', '2026-11-06T10:00:00Z', 2, FALSE, 'America/Costa_Rica'),
(2, 2, 201, NULL, 20, 21, 1, 'reservada',    '2026-11-06T14:00:00Z', '2026-11-06T14:40:00Z', '2026-11-05T14:00:00Z', '2026-11-05T14:00:00Z', 1, FALSE, 'America/Costa_Rica'),
-- 202: Clínica 2 ausente (anticipación = 48h)
(2, 2, 202, NULL, 20, 21, 3, 'ausente',      '2026-11-08T14:00:00Z', '2026-11-08T14:40:00Z', '2026-11-06T14:00:00Z', '2026-11-08T15:00:00Z', 2, FALSE, 'America/Costa_Rica'),

-- 301 y 302: Clínica 3 (2026-12) -> DENOMINADORES NULOS
-- 301: solo reservada (ausentismo = NULL, cancelación = 0%)
(2, 3, 301, NULL, 30, 31, 1, 'reservada',    '2026-12-02T14:00:00Z', '2026-12-02T14:45:00Z', '2026-12-01T14:00:00Z', '2026-12-01T14:00:00Z', 1, FALSE, 'America/Costa_Rica'),
-- 302: solo reprogramada (ausentismo = NULL, cancelación = NULL, anticipación = NULL)
(2, 3, 302, NULL, 31, 31, 5, 'reprogramada', '2026-12-03T14:00:00Z', '2026-12-03T14:45:00Z', '2026-12-02T14:00:00Z', '2026-12-02T18:00:00Z', 2, FALSE, 'America/Costa_Rica'),

-- 901 y 902: REGISTROS INVÁLIDOS -> deben ir a cuarentena con motivo
(2, 1, 901, NULL, 10, 11, 9, 'estado_falso', '2026-11-10T14:00:00Z', '2026-11-10T14:00:00Z', '2026-11-09T14:00:00Z', '2026-11-09T14:00:00Z', 1, FALSE, 'America/Costa_Rica'),
(2, 2, 902, NULL, 20, 9999, 1, 'reservada',  '2026-11-11T14:00:00Z', '2026-11-11T14:30:00Z', '2026-11-10T14:00:00Z', '2026-11-10T14:00:00Z', 1, FALSE, 'America/Costa_Rica');
