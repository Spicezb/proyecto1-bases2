-- MediCitas Etapa 2: migración no destructiva para bases OLTP de Etapa 1.
-- Ejecutar una sola vez al actualizar un volumen PostgreSQL existente.
-- Es idempotente: puede repetirse si ya se aplicó parcialmente.
-- IMPORTANTE: NO ejecutar BD/01-creacion.sql sobre una base existente.

BEGIN;

-- E2-1: cada cita mantiene su versión y el vínculo de reprogramación.
ALTER TABLE public.appointments
    ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS previousappointmentid INTEGER;

-- La versión de las citas anteriores se inicializa en 1: no es posible
-- reconstruir retroactivamente cambios históricos que nunca se registraron.
UPDATE public.appointments SET version = 1 WHERE version IS NULL;
ALTER TABLE public.appointments
    ALTER COLUMN version SET DEFAULT 1,
    ALTER COLUMN version SET NOT NULL;

DO $migration$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.appointments'::regclass
          AND contype = 'c'
          AND pg_get_constraintdef(oid) ILIKE '%version%'
    ) THEN
        ALTER TABLE public.appointments
            ADD CONSTRAINT ck_appointments_olap_version CHECK (version >= 1);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.appointments'::regclass
          AND contype = 'f'
          AND pg_get_constraintdef(oid) LIKE 'FOREIGN KEY (previousappointmentid)%'
    ) THEN
        ALTER TABLE public.appointments
            ADD CONSTRAINT fk_appointments_previous
            FOREIGN KEY (previousappointmentid)
            REFERENCES public.appointments(appointmentid);
    END IF;
END
$migration$;

-- E2-2: acceso eficiente por watermark compuesto.
CREATE INDEX IF NOT EXISTS idx_appointments_olap_watermark
    ON public.appointments (updatedat, appointmentid);

COMMIT;
