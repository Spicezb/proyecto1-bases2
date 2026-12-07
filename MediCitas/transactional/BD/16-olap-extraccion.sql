-- ============================================================================
-- SOPORTE OLAP / ETL DE PERMISOS MÍNIMOS (ETAPA 2)
-- Requisitos cubiertos: E2-1, E2-2, E2-10 y Módulo SCD Tipo 2
-- ============================================================================
-- Principios de seguridad aplicados:
--   1. rol_etl_lectura NO tiene acceso a ninguna tabla de public ni BYPASSRLS.
--   2. rol_etl_definer (NOLOGIN) únicamente tiene SELECT sobre las tablas y
--      columnas estrictamente analíticas (NUNCA clinicalnotes, patients,
--      clinicpatients, auditlogs ni PII como identification/email/phone).
--   3. Toda extracción pasa por el esquema dedicado olap_extract.
-- ============================================================================

BEGIN;

-- 1. Rol interno definidor para vistas/funciones de lectura analítica sin PII
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rol_etl_definer') THEN
        CREATE ROLE rol_etl_definer WITH
            NOLOGIN
            NOSUPERUSER
            BYPASSRLS
            NOCREATEDB
            NOCREATEROLE;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rol_etl_lectura') THEN
        CREATE ROLE rol_etl_lectura WITH
            NOLOGIN
            NOSUPERUSER
            NOBYPASSRLS
            NOCREATEDB
            NOCREATEROLE;
    END IF;
END $$;

-- 2. Permisos mínimos estrictos para rol_etl_definer (solo lectura no-PII)
GRANT USAGE ON SCHEMA public TO rol_etl_definer;

GRANT SELECT ON
    public.clinics,
    public.appointments,
    public.appointmentstatuses,
    public.clinicprofessionals,
    public.professionals,
    public.professionalspecialties,
    public.specialties,
    public.clinicservices,
    public.services
TO rol_etl_definer;

-- Acceso a nivel de columna en users: excluye explícitamente identification, email, phone y providerid
GRANT SELECT (userid, name, lastname, isactive, updatedat)
ON public.users
TO rol_etl_definer;

-- Garantizar explícitamente que rol_etl_lectura NO tenga acceso al esquema public ni a sus tablas
REVOKE ALL ON SCHEMA public FROM rol_etl_lectura;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM rol_etl_lectura;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM rol_etl_lectura;

-- 3. Esquema dedicado para extracción analítica
CREATE SCHEMA IF NOT EXISTS olap_extract AUTHORIZATION rol_etl_definer;
REVOKE ALL ON SCHEMA olap_extract FROM PUBLIC;
GRANT USAGE ON SCHEMA olap_extract TO rol_etl_lectura;

-- ============================================================================
-- 4. FUNCIONES DE EXTRACCIÓN (SECURITY DEFINER propiedad de rol_etl_definer)
-- ============================================================================

-- 4.1 Extracción incremental y completa de citas (E2-1, E2-2)
-- Soporta corte por marca de agua compuesta (updatedat, appointmentid) y límite superior (upper_bound)
CREATE OR REPLACE FUNCTION olap_extract.extraer_citas(
    p_last_updated_at TIMESTAMPTZ DEFAULT NULL,
    p_last_appointment_id INT DEFAULT 0,
    p_upper_bound TIMESTAMPTZ DEFAULT NULL
)
RETURNS TABLE (
    clinic_id INT,
    appointment_id INT,
    previous_appointment_id INT,
    clinic_professional_id INT,
    clinic_service_id INT,
    appointment_status_id INT,
    status_name VARCHAR(12),
    scheduled_start_at TIMESTAMPTZ,
    scheduled_end_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ,
    version INT,
    is_blocked BOOLEAN,
    clinic_timezone VARCHAR(50)
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT
        a.clinicid AS clinic_id,
        a.appointmentid AS appointment_id,
        a.previousappointmentid AS previous_appointment_id,
        a.clinicprofessionalid AS clinic_professional_id,
        a.clinicserviceid AS clinic_service_id,
        a.appointmentstatusid AS appointment_status_id,
        s.name AS status_name,
        a.date AS scheduled_start_at,
        a.enddatetime AS scheduled_end_at,
        a.createdat AS created_at,
        a.updatedat AS updated_at,
        a.version AS version,
        a.isblocked AS is_blocked,
        c.clinictimezone AS clinic_timezone
    FROM public.appointments a
    JOIN public.appointmentstatuses s
        ON s.appointmentstatusid = a.appointmentstatusid
    JOIN public.clinics c
        ON c.clinicid = a.clinicid
    WHERE (
        p_last_updated_at IS NULL
        OR a.updatedat > p_last_updated_at
        OR (a.updatedat = p_last_updated_at AND a.appointmentid > COALESCE(p_last_appointment_id, 0))
    )
    AND (
        p_upper_bound IS NULL
        OR a.updatedat <= p_upper_bound
    )
    ORDER BY a.updatedat ASC, a.appointmentid ASC;
$$;
CREATE OR REPLACE FUNCTION olap_extract.extraer_clinicas()
RETURNS TABLE (
    clinic_id INT,
    clinic_name VARCHAR(100),
    clinic_timezone VARCHAR(50),
    is_active BOOLEAN,
    created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT
        c.clinicid AS clinic_id,
        c.name AS clinic_name,
        c.clinictimezone AS clinic_timezone,
        c.isactive AS is_active,
        c.createdat AS created_at,
        c.updatedat AS updated_at
    FROM public.clinics c
    ORDER BY c.clinicid ASC;
$$;
CREATE OR REPLACE FUNCTION olap_extract.extraer_profesionales()
RETURNS TABLE (
    clinic_id INT,
    clinic_professional_id INT,
    professional_id INT,
    license_id VARCHAR(15),
    professional_name TEXT,
    primary_specialty_id INT,
    primary_specialty_name VARCHAR(50),
    is_active BOOLEAN,
    created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT
        cp.clinicid AS clinic_id,
        cp.clinicprofessionalid AS clinic_professional_id,
        p.professionalid AS professional_id,
        p.licenseid AS license_id,
        TRIM(u.name || ' ' || u.lastname) AS professional_name,
        esp.specialtyid AS primary_specialty_id,
        esp.specialty_name AS primary_specialty_name,
        (cp.isactive AND p.isactive AND u.isactive) AS is_active,
        cp.createdat AS created_at,
        GREATEST(
            cp.updatedat,
            p.updatedat,
            u.updatedat,
            COALESCE(esp.spec_updated_at, cp.updatedat)
        ) AS updated_at
    FROM public.clinicprofessionals cp
    JOIN public.professionals p
        ON p.professionalid = cp.professionalid
    JOIN public.users u
        ON u.userid = cp.userid
    LEFT JOIN LATERAL (
        SELECT
            sp.specialtyid,
            sp.name AS specialty_name,
            ps.updatedat AS spec_updated_at
        FROM public.professionalspecialties ps
        JOIN public.specialties sp
            ON sp.specialtyid = ps.specialtyid
        WHERE ps.professionalid = p.professionalid
          AND ps.isactive = TRUE
        ORDER BY ps.updatedat DESC, ps.professionalspecialtyid DESC
        LIMIT 1
    ) esp ON TRUE
    ORDER BY cp.clinicid ASC, cp.clinicprofessionalid ASC;
$$;
CREATE OR REPLACE FUNCTION olap_extract.extraer_servicios()
RETURNS TABLE (
    clinic_id INT,
    clinic_service_id INT,
    service_id INT,
    service_name VARCHAR(50),
    specialty_id INT,
    specialty_name VARCHAR(50),
    duration_minutes INT,
    is_active BOOLEAN,
    created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT
        cs.clinicid AS clinic_id,
        cs.clinicserviceid AS clinic_service_id,
        s.serviceid AS service_id,
        s.name AS service_name,
        sp.specialtyid AS specialty_id,
        sp.name AS specialty_name,
        cs.duration AS duration_minutes,
        (cs.isactive AND s.isactive) AS is_active,
        cs.createdat AS created_at,
        GREATEST(cs.updatedat, s.updatedat) AS updated_at
    FROM public.clinicservices cs
    JOIN public.services s
        ON s.serviceid = cs.serviceid
    JOIN public.specialties sp
        ON sp.specialtyid = s.specialtyid
    ORDER BY cs.clinicid ASC, cs.clinicserviceid ASC;
$$;
ALTER FUNCTION olap_extract.extraer_citas(TIMESTAMPTZ, INT, TIMESTAMPTZ) OWNER TO rol_etl_definer;
ALTER FUNCTION olap_extract.extraer_clinicas() OWNER TO rol_etl_definer;
ALTER FUNCTION olap_extract.extraer_profesionales() OWNER TO rol_etl_definer;
ALTER FUNCTION olap_extract.extraer_servicios() OWNER TO rol_etl_definer;

-- ============================================================================
-- 5. VISTAS DE EXTRACCIÓN (Facilitan lectura vía Spark JDBC sin tocar tablas base)
-- ============================================================================
CREATE OR REPLACE VIEW olap_extract.v_citas_olap AS
SELECT * FROM olap_extract.extraer_citas(NULL, 0, NULL);

CREATE OR REPLACE VIEW olap_extract.v_clinicas_olap AS
SELECT * FROM olap_extract.extraer_clinicas();

CREATE OR REPLACE VIEW olap_extract.v_profesionales_olap AS
SELECT * FROM olap_extract.extraer_profesionales();

CREATE OR REPLACE VIEW olap_extract.v_servicios_olap AS
SELECT * FROM olap_extract.extraer_servicios();

ALTER VIEW olap_extract.v_citas_olap OWNER TO rol_etl_definer;
ALTER VIEW olap_extract.v_clinicas_olap OWNER TO rol_etl_definer;
ALTER VIEW olap_extract.v_profesionales_olap OWNER TO rol_etl_definer;
ALTER VIEW olap_extract.v_servicios_olap OWNER TO rol_etl_definer;

-- ============================================================================
-- 6. PERMISOS FINALES (Solo rol_etl_lectura puede invocar olap_extract)
-- ============================================================================
REVOKE ALL ON FUNCTION olap_extract.extraer_citas(TIMESTAMPTZ, INT, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION olap_extract.extraer_clinicas() FROM PUBLIC;
REVOKE ALL ON FUNCTION olap_extract.extraer_profesionales() FROM PUBLIC;
REVOKE ALL ON FUNCTION olap_extract.extraer_servicios() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION olap_extract.extraer_citas(TIMESTAMPTZ, INT, TIMESTAMPTZ) TO rol_etl_lectura;
GRANT EXECUTE ON FUNCTION olap_extract.extraer_clinicas() TO rol_etl_lectura;
GRANT EXECUTE ON FUNCTION olap_extract.extraer_profesionales() TO rol_etl_lectura;
GRANT EXECUTE ON FUNCTION olap_extract.extraer_servicios() TO rol_etl_lectura;

GRANT SELECT ON
    olap_extract.v_citas_olap,
    olap_extract.v_clinicas_olap,
    olap_extract.v_profesionales_olap,
    olap_extract.v_servicios_olap
TO rol_etl_lectura;

COMMIT;
