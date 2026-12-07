-- BD/21-restaurar-consultas-clinica.sql
-- Regresion Etapa 1/CA8: sincroniza la base existente con el contrato de
-- las consultas de profesionales y servicios del repositorio MediCitas.
-- No modifica tablas ni datos; no elimina funciones en cascada.
-- Si algo falla, toda la transaccion se revierte.

BEGIN;

-- PostgreSQL no permite cambiar la lista de columnas de RETURNS TABLE
-- mediante CREATE OR REPLACE. La funcion vieja tiene 7 columnas y el
-- backend necesita 8 (incluida especialidades).
-- Solo eliminar si la firma de salida aun carece de especialidades,
-- permitiendo repetir la migracion sin recrear innecesariamente la funcion.
DO $migration$
BEGIN
    IF to_regprocedure('public.consultarprofesionales(integer,integer)') IS NOT NULL
       AND pg_get_function_result(
           to_regprocedure('public.consultarprofesionales(integer,integer)')
       ) NOT ILIKE '%especialidades%'
    THEN
        DROP FUNCTION public.consultarprofesionales(integer,integer);
    END IF;
END;
$migration$;

CREATE OR REPLACE FUNCTION public.consultarprofesionales(
    p_clinicid integer,
    p_auditpersonid integer
)
RETURNS TABLE (
    clinicprofessionalid integer,
    professionalid integer,
    userid integer,
    name varchar,
    lastname varchar,
    licenseid varchar,
    isactive boolean,
    especialidades varchar[]
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $function$
BEGIN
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
        cp.clinicprofessionalid,
        p.professionalid,
        u.userid,
        u.name,
        u.lastname,
        p.licenseid,
        cp.isactive,
        COALESCE(
            ARRAY_AGG(DISTINCT s.name ORDER BY s.name)
                FILTER (WHERE s.specialtyid IS NOT NULL),
            ARRAY[]::varchar[]
        )::varchar[] AS especialidades
    FROM public.clinicprofessionals cp
    JOIN public.professionals p
      ON p.professionalid = cp.professionalid
    JOIN public.users u
      ON u.userid = cp.userid
    LEFT JOIN public.professionalspecialties ps
      ON ps.professionalid = p.professionalid
     AND ps.isactive = TRUE
    LEFT JOIN public.specialties s
      ON s.specialtyid = ps.specialtyid
     AND s.isactive = TRUE
    WHERE cp.clinicid = p_clinicid
    GROUP BY
        cp.clinicprofessionalid,
        p.professionalid,
        u.userid,
        u.name,
        u.lastname,
        p.licenseid,
        cp.isactive
    ORDER BY u.lastname, u.name;
END;
$function$;

-- Restaurar el propietario y los permisos de la arquitectura RLS.
ALTER FUNCTION public.consultarprofesionales(integer,integer) OWNER TO rol_security;
REVOKE ALL ON FUNCTION public.consultarprofesionales(integer,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.consultarprofesionales(integer,integer)
TO rol_admin_general, rol_admin_clinica, rol_recepcion, rol_profesional;

-- La firma de consultarservicios no cambia, por lo que CREATE OR REPLACE
-- conserva dependencias. El alias u elimina la ambiguedad de isactive
-- con la columna de salida RETURNS TABLE.
CREATE OR REPLACE FUNCTION public.consultarservicios(
    p_clinicid integer,
    p_auditpersonid integer
)
RETURNS TABLE (
    clinicserviceid integer,
    serviceid integer,
    name varchar,
    specialtyid integer,
    duration integer,
    isactive boolean
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $function$
BEGIN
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
        cs.clinicserviceid,
        s.serviceid,
        s.name,
        s.specialtyid,
        cs.duration,
        cs.isactive
    FROM public.clinicservices cs
    JOIN public.services s
      ON s.serviceid = cs.serviceid
    WHERE cs.clinicid = p_clinicid
    ORDER BY s.name;
END;
$function$;

ALTER FUNCTION public.consultarservicios(integer,integer) OWNER TO rol_security;
REVOKE ALL ON FUNCTION public.consultarservicios(integer,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.consultarservicios(integer,integer)
TO rol_admin_general, rol_admin_clinica, rol_recepcion, rol_profesional;

COMMIT;
