-- MediCitas Etapa 2: ajustar procedimientos de cambio de estado y reprogramacion.
-- Procedimientos extraidos sin modificar de BD/04-citasAgendaSP.sql
-- del repositorio proyecto1-bases2.zip entregado en esta conversacion.
-- No se modifican citas existentes. Requiere la migracion OLAP previa.
-- Ejecutar con psql -v ON_ERROR_STOP=1; si hay errores se revierte todo.
BEGIN;

CREATE OR REPLACE PROCEDURE reprogramarcita(
    p_clinicid INT,
    p_auditpersonid INT,
    p_appointmentid INT,
    p_newprofessionalid INT,
    p_newserviceid INT,
    p_newdate TIMESTAMPTZ
)
LANGUAGE plpgsql
AS $$
DECLARE
    v_patientid INT;
    v_duration INT;
    v_enddatetime TIMESTAMPTZ;
    v_newappointmentid INT;
    v_localdate DATE;
BEGIN
    -- Validar que el usuario sea recepción o administrador de clínica
    IF NOT EXISTS (
        SELECT 1
        FROM users
        WHERE userid = p_auditpersonid
          AND clinicid = p_clinicid
          AND roleid IN (2, 3)
          AND isactive
    ) THEN
        RAISE EXCEPTION 'Solo recepción o el administrador de clínica puede reprogramar citas.';
    END IF;

    -- Obtener el paciente de la cita original
    SELECT clinicpatientid
    INTO v_patientid
    FROM appointments
    WHERE appointmentid = p_appointmentid
      AND clinicid = p_clinicid
      AND appointmentstatusid = 1
      AND isblocked = false
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Cita vigente no encontrada.';
    END IF;

    -- Obtener la duración del nuevo servicio
    SELECT duration
    INTO v_duration
    FROM clinicservices
    WHERE clinicserviceid = p_newserviceid
      AND clinicid = p_clinicid
      AND isactive;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Servicio no disponible en la clínica.';
    END IF;

    -- Validar que el nuevo profesional tenga asignado el servicio
    IF NOT EXISTS (
        SELECT 1
        FROM clinicprofessionalservices cps
        JOIN clinicprofessionals cp
            ON cp.clinicprofessionalid = cps.clinicprofessionalid
        WHERE cps.clinicprofessionalid = p_newprofessionalid
          AND cps.clinicserviceid = p_newserviceid
          AND cps.isactive
          AND cp.clinicid = p_clinicid
          AND cp.isactive
    ) THEN
        RAISE EXCEPTION 'Servicio no disponible para el profesional.';
    END IF;

    -- Calcular la hora de finalización
    v_enddatetime := p_newdate + make_interval(mins => v_duration);

    -- Marcar la cita original como reprogramada
    UPDATE appointments
    SET appointmentstatusid = 5,
        updatedat = now(),
        version = version + 1,
        auditpersonid = p_auditpersonid
    WHERE appointmentid = p_appointmentid;

    -- Obtener la fecha local de la clínica
    SELECT (p_newdate AT TIME ZONE clinictimezone)::date
    INTO v_localdate
    FROM clinics
    WHERE clinicid = p_clinicid;

    -- Validar que el nuevo intervalo esté disponible
    IF NOT EXISTS (
        SELECT 1
        FROM consultardisponibilidad(
            p_clinicid,
            p_auditpersonid,
            p_newprofessionalid,
            v_localdate
        ) d
        WHERE d.slotstart <= p_newdate
          AND d.slotend >= v_enddatetime
    ) THEN
        RAISE EXCEPTION 'El nuevo espacio no está disponible.';
    END IF;

    -- Crear la nueva cita
    INSERT INTO appointments(
        clinicpatientid,
        clinicid,
        clinicprofessionalid,
        clinicserviceid,
        appointmentstatusid,
        date,
        enddatetime,
        previousappointmentid,
        auditpersonid
    )
    VALUES (
        v_patientid,
        p_clinicid,
        p_newprofessionalid,
        p_newserviceid,
        1,
        p_newdate,
        v_enddatetime,
        p_appointmentid,
        p_auditpersonid
    )
    RETURNING appointmentid INTO v_newappointmentid;

    CALL registrarlog(
        p_clinicid,
        p_auditpersonid,
        3,
        3,
        p_appointmentid,
        1,
        v_patientid
    );
END;
$$;

CREATE OR REPLACE PROCEDURE cambiarestadocita(
    p_clinicid INT,
    p_auditpersonid INT,
    p_appointmentid INT,
    p_newstatusid INT,
    p_cancellationreason VARCHAR(250) DEFAULT NULL
)
LANGUAGE plpgsql
AS $$
DECLARE
    v_status INT;
    v_date TIMESTAMPTZ;
    v_clinicpatientid INT;
BEGIN
    -- Obtener y bloquear la cita
    SELECT appointmentstatusid, date, clinicpatientid
    INTO v_status, v_date, v_clinicpatientid
    FROM appointments
    WHERE appointmentid = p_appointmentid
      AND clinicid = p_clinicid
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Cita no encontrada.';
    END IF;

    -- Validar transición de estado
    IF v_status <> 1 OR p_newstatusid NOT IN (2, 3, 4) THEN
        RAISE EXCEPTION 'Transición de estado inválida.';
    END IF;

    -- Validar que la cita ya haya comenzado
    IF p_newstatusid IN (2, 3) AND now() < v_date THEN
        RAISE EXCEPTION 'El desenlace solo se registra después de la hora de inicio.';
    END IF;

    -- Validar permisos para cancelar
    IF p_newstatusid = 4 AND NOT EXISTS (
        SELECT 1
        FROM users
        WHERE userid = p_auditpersonid
          AND clinicid = p_clinicid
          AND roleid IN (2, 3)
          AND isactive
    ) THEN
        RAISE EXCEPTION 'Solo recepción o el administrador de clínica puede cancelar citas.';
    END IF;

    -- Validar que el profesional asignado, recepción o administrador de clínica registre el desenlace
    IF p_newstatusid IN (2, 3) AND NOT EXISTS (
        SELECT 1
        FROM users u
        JOIN appointments a ON a.appointmentid = p_appointmentid
        LEFT JOIN clinicprofessionals cp
          ON cp.clinicprofessionalid = a.clinicprofessionalid
         AND cp.clinicid = p_clinicid
         AND cp.userid = u.userid
        WHERE u.userid = p_auditpersonid
          AND u.clinicid = p_clinicid
          AND u.isactive
          AND a.clinicid = p_clinicid
          AND (
              u.roleid IN (2, 3)
              OR (u.roleid = 4 AND cp.clinicprofessionalid IS NOT NULL)
          )
    ) THEN
        RAISE EXCEPTION 'Solo el profesional asignado, recepción o el administrador de clínica puede registrar el desenlace.';
    END IF;

    UPDATE appointments
    SET appointmentstatusid = p_newstatusid,
        cancellationreason = CASE
            WHEN p_newstatusid = 4 THEN p_cancellationreason
            ELSE cancellationreason
        END,
        auditpersonid = p_auditpersonid,
        updatedat = now(),
        version = version + 1
    WHERE appointmentid = p_appointmentid;

    CALL registrarlog(
        p_clinicid,
        p_auditpersonid,
        CASE WHEN p_newstatusid = 4 THEN 4 ELSE 3 END,
        3,
        p_appointmentid,
        1,
        v_clinicpatientid
    );
END;
$$;

COMMIT;
