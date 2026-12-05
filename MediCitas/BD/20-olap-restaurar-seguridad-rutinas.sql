-- MediCitas Etapa 2: restaurar el contexto de seguridad de las dos
-- rutinas modificadas por la migracion 19.
--
-- Contexto: BD/15-RLS.sql da la propiedad y SECURITY DEFINER a rol_security
-- para que los usuarios de aplicacion invoquen SP sin acceso directo a tablas.
-- CREATE OR REPLACE PROCEDURE sin SECURITY DEFINER puede restablecer
-- SECURITY INVOKER y provocar SQLSTATE 42501 al leer appointments.
--
-- No concede permisos directos a los usuarios, no deshabilita RLS y
-- no modifica registros de citas.
BEGIN;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rol_security') THEN
        RAISE EXCEPTION 'Falta rol_security: ejecutar/diagnosticar BD/15-RLS.sql antes';
    END IF;
    IF NOT has_table_privilege('rol_security', 'public.appointments', 'SELECT')
       OR NOT has_table_privilege('rol_security', 'public.appointments', 'UPDATE') THEN
        RAISE EXCEPTION 'rol_security no tiene SELECT/UPDATE sobre appointments';
    END IF;
    IF (SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname='rol_security') THEN
        RAISE EXCEPTION 'rol_security no debe ser SUPERUSER ni BYPASSRLS';
    END IF;
END $$;

ALTER PROCEDURE public.cambiarestadocita(integer, integer, integer, integer, character varying)
    OWNER TO rol_security;
ALTER PROCEDURE public.cambiarestadocita(integer, integer, integer, integer, character varying)
    SECURITY DEFINER;
ALTER PROCEDURE public.cambiarestadocita(integer, integer, integer, integer, character varying)
    SET search_path = pg_catalog, public;

ALTER PROCEDURE public.reprogramarcita(integer, integer, integer, integer, integer, timestamp with time zone)
    OWNER TO rol_security;
ALTER PROCEDURE public.reprogramarcita(integer, integer, integer, integer, integer, timestamp with time zone)
    SECURITY DEFINER;
ALTER PROCEDURE public.reprogramarcita(integer, integer, integer, integer, integer, timestamp with time zone)
    SET search_path = pg_catalog, public;

COMMIT;
