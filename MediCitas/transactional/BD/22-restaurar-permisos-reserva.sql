-- Migración consolidada CA8: restaurar permisos de reservarcita y
-- la función consultarserviciosprofesional y los permisos de crearbloqueo.
-- Idempotente y transaccional para la base local de pruebas.
-- MediCitas / BD/22-restaurar-permisos-reserva.sql
-- CA8 (regresion de Etapa 1): una base previamente inicializada conserva
-- una version de reservarcita que restringe la operacion a roleid = 3.
-- La API y el codigo vigente de BD/04-citasAgendaSP.sql permiten
-- recepcion (roleid = 3) y administrador de clinica (roleid = 2).
-- Se mantiene toda la logica de disponibilidad y exclusion de traslapes.
-- Esta migracion no modifica datos, ni deshabilita RLS, ni elimina objetos.
-- Se puede repetir: CREATE OR REPLACE conserva la firma y las dependencias.

BEGIN;

CREATE OR REPLACE PROCEDURE public.reservarcita(
    p_clinicid INT,
    p_auditpersonid INT,
    p_clinicpatientid INT,
    p_clinicprofessionalid INT,
    p_clinicserviceid INT,
    p_date TIMESTAMPTZ
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_duration INT;
    v_enddatetime TIMESTAMPTZ;
    v_appointmentid INT;
    v_localdate DATE;
BEGIN
    -- Validar que el usuario sea recepción o administrador de clínica
    IF NOT EXISTS (
        SELECT 1
        FROM public.users u
        WHERE u.userid = p_auditpersonid
          AND u.clinicid = p_clinicid
          AND u.roleid IN (2, 3)
          AND u.isactive
    ) THEN
        RAISE EXCEPTION 'Solo recepción o el administrador de clínica puede reservar citas.';
    END IF;

    -- Validar que el paciente pertenezca a la clínica
    IF NOT EXISTS (
        SELECT 1
        FROM clinicpatients
        WHERE clinicpatientid = p_clinicpatientid
          AND clinicid = p_clinicid
          AND isactive
    ) THEN
        RAISE EXCEPTION 'Paciente no pertenece a la clínica.';
    END IF;

    -- Obtener la duración del servicio
    SELECT cs.duration
    INTO v_duration
    FROM clinicservices cs
    WHERE cs.clinicserviceid = p_clinicserviceid
      AND cs.clinicid = p_clinicid
      AND cs.isactive;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Servicio no disponible en la clínica.';
    END IF;

    -- Validar que el profesional tenga asignado el servicio
    IF NOT EXISTS (
        SELECT 1
        FROM clinicprofessionalservices cps
        JOIN clinicprofessionals cp
            ON cp.clinicprofessionalid = cps.clinicprofessionalid
        WHERE cps.clinicprofessionalid = p_clinicprofessionalid
          AND cps.clinicserviceid = p_clinicserviceid
          AND cps.isactive
          AND cp.clinicid = p_clinicid
          AND cp.isactive
    ) THEN
        RAISE EXCEPTION 'Servicio no disponible para el profesional.';
    END IF;

    -- Calcular la hora de finalización
    v_enddatetime := p_date + make_interval(mins => v_duration);

    -- Obtener la fecha local de la clínica
    SELECT (p_date AT TIME ZONE clinictimezone)::date
    INTO v_localdate
    FROM clinics
    WHERE clinicid = p_clinicid;

    -- Validar que el intervalo libre sea suficiente
    IF NOT EXISTS (
        SELECT 1
        FROM consultardisponibilidad(
            p_clinicid,
            p_auditpersonid,
            p_clinicprofessionalid,
            v_localdate
        ) d
        WHERE d.slotstart <= p_date
          AND d.slotend >= v_enddatetime
    ) THEN
        RAISE EXCEPTION 'El espacio solicitado no está disponible.';
    END IF;

    -- Registrar la cita
    -- Las restricciones EXCLUDE controlan los traslapes
    INSERT INTO appointments(
        clinicpatientid,
        clinicid,
        clinicprofessionalid,
        clinicserviceid,
        appointmentstatusid,
        date,
        enddatetime,
        auditpersonid
    )
    VALUES (
        p_clinicpatientid,
        p_clinicid,
        p_clinicprofessionalid,
        p_clinicserviceid,
        1,
        p_date,
        v_enddatetime,
        p_auditpersonid
    )
    RETURNING appointmentid INTO v_appointmentid;

    CALL registrarlog(
        p_clinicid,
        p_auditpersonid,
        2,
        3,
        v_appointmentid,
        1,
        p_clinicpatientid
    );
END;
$$;

-- Mantener el modelo de permisos de BD/15-RLS.sql.
ALTER PROCEDURE public.reservarcita(
    integer, integer, integer, integer, integer, timestamp with time zone
) OWNER TO rol_security;
ALTER PROCEDURE public.reservarcita(
    integer, integer, integer, integer, integer, timestamp with time zone
) SECURITY DEFINER;
ALTER PROCEDURE public.reservarcita(
    integer, integer, integer, integer, integer, timestamp with time zone
) SET search_path = pg_catalog, public;

REVOKE ALL ON PROCEDURE public.reservarcita(
    integer, integer, integer, integer, integer, timestamp with time zone
) FROM PUBLIC;
GRANT EXECUTE ON PROCEDURE public.reservarcita(
    integer, integer, integer, integer, integer, timestamp with time zone
) TO rol_admin_clinica, rol_recepcion;

-- Fallar y revertir si la definicion no contiene la regla esperada.
DO $verify$
BEGIN
    IF position('u.roleid IN (2, 3)' IN pg_get_functiondef(
        'public.reservarcita(integer,integer,integer,integer,integer,timestamp with time zone)'::regprocedure
    )) = 0 THEN
        RAISE EXCEPTION 'reservarcita no tiene la regla esperada para roles 2 y 3';
    END IF;
END
$verify$;


-- CA8: restaurar consulta de servicios del profesional


CREATE OR REPLACE FUNCTION public.consultarserviciosprofesional(
    p_clinicid integer,
    p_auditpersonid integer,
    p_clinicprofessionalid integer
)
RETURNS TABLE (
    clinicprofessionalserviceid integer,
    clinicserviceid integer,
    servicename varchar,
    specialtyname varchar,
    duration integer
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $function$
BEGIN
    -- Solo personal activo perteneciente a la clinica solicitada.
    IF NOT EXISTS (
        SELECT 1
        FROM public.users u
        WHERE u.userid = p_auditpersonid
          AND u.clinicid = p_clinicid
          AND u.roleid IN (2, 3, 4)
          AND u.isactive = TRUE
    ) THEN
        RAISE EXCEPTION 'Acceso denegado.';
    END IF;

    RETURN QUERY
    SELECT
        cps.clinicprofessionalserviceid,
        cs.clinicserviceid,
        s.name,
        sp.name,
        cs.duration
    FROM public.clinicprofessionalservices cps
    JOIN public.clinicprofessionals cp
      ON cp.clinicprofessionalid = cps.clinicprofessionalid
     AND cp.clinicid = p_clinicid
    JOIN public.clinicservices cs
      ON cs.clinicserviceid = cps.clinicserviceid
     AND cs.clinicid = p_clinicid
    JOIN public.services s
      ON s.serviceid = cs.serviceid
    JOIN public.specialties sp
      ON sp.specialtyid = s.specialtyid
    WHERE cps.clinicprofessionalid = p_clinicprofessionalid
      AND cps.isactive = TRUE
      AND cs.isactive = TRUE
    ORDER BY s.name ASC;
END;
$function$;

-- Mantener la arquitectura de permisos y RLS de BD/15-RLS.sql.
ALTER FUNCTION public.consultarserviciosprofesional(integer,integer,integer)
    OWNER TO rol_security;
REVOKE ALL ON FUNCTION public.consultarserviciosprofesional(integer,integer,integer)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.consultarserviciosprofesional(integer,integer,integer)
    TO rol_admin_clinica, rol_recepcion, rol_profesional;

-- Si la rutina quedo con otra firma, abortar toda la transaccion.
DO $verify$
BEGIN
    IF to_regprocedure('public.consultarserviciosprofesional(integer,integer,integer)') IS NULL THEN
        RAISE EXCEPTION 'No se pudo crear consultarserviciosprofesional(integer,integer,integer)';
    END IF;
END;
$verify$;



-- CA8 / I3: permitir bloqueos por administrador de clínica (rol 2) o
-- profesional de salud (rol 4), exclusivamente en su propia agenda.
-- La versión antigua instalada rechazaba a todo profesional.
CREATE OR REPLACE PROCEDURE public.crearbloqueo(
    p_clinicid integer,
    p_auditpersonid integer,
    p_clinicprofessionalid integer,
    p_startdatetime timestamp with time zone,
    p_enddatetime timestamp with time zone,
    p_reason character varying
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $procedure$
DECLARE
    v_roleid integer;
    v_target_userid integer;
BEGIN
    -- El usuario debe estar activo y pertenecer a la clínica indicada.
    SELECT u.roleid
      INTO v_roleid
    FROM public.users u
    WHERE u.userid = p_auditpersonid
      AND u.clinicid = p_clinicid
      AND u.isactive = TRUE;

    IF v_roleid IS NULL OR v_roleid NOT IN (2, 4) THEN
        RAISE EXCEPTION 'Solo el administrador de clínica o el propio profesional puede crear bloqueos.';
    END IF;

    -- El bloqueo no puede referirse a un profesional de otra clínica.
    SELECT cp.userid
      INTO v_target_userid
    FROM public.clinicprofessionals cp
    WHERE cp.clinicprofessionalid = p_clinicprofessionalid
      AND cp.clinicid = p_clinicid
      AND cp.isactive = TRUE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'El profesional no pertenece a esta clínica o está inactivo.';
    END IF;

    -- Un profesional solo puede bloquear su propia agenda.
    IF v_roleid = 4 AND v_target_userid IS DISTINCT FROM p_auditpersonid THEN
        RAISE EXCEPTION 'Solo puede gestionar sus propios bloqueos.';
    END IF;

    IF p_startdatetime IS NULL OR p_enddatetime IS NULL
       OR p_enddatetime <= p_startdatetime THEN
        RAISE EXCEPTION 'La fecha de finalización debe ser posterior a la fecha de inicio.';
    END IF;

    INSERT INTO public.scheduleblocks (
        clinicprofessionalid,
        startdatetime,
        enddatetime,
        reason,
        auditpersonid
    ) VALUES (
        p_clinicprofessionalid,
        p_startdatetime,
        p_enddatetime,
        p_reason,
        p_auditpersonid
    );
END;
$procedure$;

ALTER PROCEDURE public.crearbloqueo(
    integer, integer, integer, timestamp with time zone, timestamp with time zone, character varying
) OWNER TO rol_security;
REVOKE ALL ON PROCEDURE public.crearbloqueo(
    integer, integer, integer, timestamp with time zone, timestamp with time zone, character varying
) FROM PUBLIC;
GRANT EXECUTE ON PROCEDURE public.crearbloqueo(
    integer, integer, integer, timestamp with time zone, timestamp with time zone, character varying
) TO rol_admin_clinica, rol_profesional;

-- Comprobación de que se instaló la autorización requerida.
DO $verify$
BEGIN
    IF position('v_roleid NOT IN (2, 4)' IN pg_get_functiondef(
        'public.crearbloqueo(integer,integer,integer,timestamp with time zone,timestamp with time zone,character varying)'::regprocedure
    )) = 0 THEN
        RAISE EXCEPTION 'crearbloqueo no permite los roles previstos (2 y 4)';
    END IF;
END;
$verify$;

COMMIT;
