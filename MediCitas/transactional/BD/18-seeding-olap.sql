-- ============================================================================
-- SEEDING ANALÍTICO OLAP (ETAPA 2): ~10,500 CITAS SINTÉTICAS REPRODUCIBLES
-- ============================================================================
-- Semilla determinística: setseed(0.2026)
-- Rango temporal: 12 meses históricos (2025-11-01 a 2026-10-31)
--   - No interfiere con las pruebas de concurrencia futuras de la Etapa 1.
--   - Cubre las 3 clínicas, 6 profesionales, 6 servicios y los 5 estados:
--     1=reservada, 2=atendida, 3=ausente, 4=cancelada, 5=reprogramada.
--   - Genera reprogramaciones reales con vínculo previousappointmentid y version=2.
--   - Variación estacional y por clínica/profesional para dashboards y benchmark.
--   - 100% libre de colisiones GiST (cuadrícula de 2h con duraciones <= 45 min).
-- ============================================================================

DO $$
DECLARE
    v_prof          RECORD;
    v_patients      INT[];
    v_num_patients  INT;
    v_audit_user    INT;
    v_day           DATE;
    v_day_idx       INT;
    v_slot          INT;
    v_hour          INT;
    v_start_ts      TIMESTAMPTZ;
    v_end_ts        TIMESTAMPTZ;
    v_created_ts    TIMESTAMPTZ;
    v_updated_ts    TIMESTAMPTZ;
    v_patient_id    INT;
    v_rand          DOUBLE PRECISION;
    v_rand_follow   DOUBLE PRECISION;
    v_status_id     INT;
    v_follow_status INT;
    v_version       INT;
    v_cancel_reason VARCHAR(250);
    v_antic_hours   INT;
    v_orig_id       INT;
    v_prof_rank     INT;
    v_absent_cut    DOUBLE PRECISION;
    v_cancel_cut    DOUBLE PRECISION;
    v_reprog_cut    DOUBLE PRECISION;
    v_res_cut       DOUBLE PRECISION;
    v_inserted      INT := 0;
BEGIN
    -- Fijar semilla reproducible para generación determinística
    PERFORM setseed(0.2026);

    -- Evitar duplicación si el script se corriera manualmente sobre una BD ya poblada
    IF (SELECT COUNT(*) FROM appointments) >= 5000 THEN
        RAISE NOTICE '18-seeding-olap.sql omitido: ya existen >= 5000 citas.';
        RETURN;
    END IF;

    -- Recorrer cada combinación activa (clínica, profesional, servicio)
    FOR v_prof IN
        SELECT
            cp.clinicid,
            cp.clinicprofessionalid,
            cs.clinicserviceid,
            cs.duration,
            ROW_NUMBER() OVER (PARTITION BY cp.clinicid ORDER BY cp.clinicprofessionalid) - 1 AS prof_rank
        FROM clinicprofessionalservices cps
        JOIN clinicprofessionals cp ON cp.clinicprofessionalid = cps.clinicprofessionalid
        JOIN clinicservices cs ON cs.clinicserviceid = cps.clinicserviceid
        WHERE cps.isactive = TRUE
          AND cp.isactive = TRUE
          AND cs.isactive = TRUE
        ORDER BY cp.clinicid, cp.clinicprofessionalid
    LOOP
        -- Pacientes activos de la clínica
        SELECT ARRAY_AGG(clinicpatientid ORDER BY clinicpatientid)
        INTO v_patients
        FROM clinicpatients
        WHERE clinicid = v_prof.clinicid
          AND isactive = TRUE;

        v_num_patients := COALESCE(array_length(v_patients, 1), 0);
        IF v_num_patients = 0 THEN
            CONTINUE;
        END IF;

        -- Usuario auditor (admin de clínica o recepción)
        SELECT MIN(userid)
        INTO v_audit_user
        FROM users
        WHERE clinicid = v_prof.clinicid
          AND roleid IN (2, 3)
          AND isactive = TRUE;

        v_prof_rank := v_prof.prof_rank;

        -- Tasas diferenciadas por clínica y profesional para riqueza visual en dashboards
        -- Clínica 1: menor ausentismo, mayor atención; Clínica 2: cancelación media; Clínica 3: mayor ausentismo
        IF v_prof.clinicid = 1 THEN
            v_absent_cut := 0.56 + 0.10 + (v_prof_rank * 0.03);
            v_cancel_cut := v_absent_cut + 0.14;
            v_reprog_cut := v_cancel_cut + 0.09;
            v_res_cut    := v_reprog_cut + 0.08;
        ELSIF v_prof.clinicid = 2 THEN
            v_absent_cut := 0.50 + 0.14 + (v_prof_rank * 0.02);
            v_cancel_cut := v_absent_cut + 0.17;
            v_reprog_cut := v_cancel_cut + 0.08;
            v_res_cut    := v_reprog_cut + 0.09;
        ELSE
            v_absent_cut := 0.44 + 0.20 + (v_prof_rank * 0.03);
            v_cancel_cut := v_absent_cut + 0.16;
            v_reprog_cut := v_cancel_cut + 0.08;
            v_res_cut    := v_reprog_cut + 0.09;
        END IF;

        -- 12 meses históricos: 2025-11-01 a 2026-10-31 (365 días)
        v_day := DATE '2025-11-01';
        v_day_idx := 0;

        WHILE v_day <= DATE '2026-10-31' LOOP
            -- Omitir domingos para realismo laboral (y variar carga en sábados)
            IF EXTRACT(DOW FROM v_day) <> 0 THEN
                -- 5 franjas separadas por 2 horas: 08:00, 10:00, 12:00, 14:00, 16:00 (hora local CR)
                -- En sábados solo 3 franjas matutinas
                FOR v_slot IN 0..(CASE WHEN EXTRACT(DOW FROM v_day) = 6 THEN 2 ELSE 4 END) LOOP
                    v_hour := 8 + (v_slot * 2);
                    v_start_ts := ((v_day + make_time(v_hour, 0, 0)) AT TIME ZONE 'America/Costa_Rica');
                    v_end_ts := v_start_ts + make_interval(mins => v_prof.duration);

                    -- Paciente único por clínica/día/franja (garantiza 0 colisiones en excludecitaspaciente)
                    v_patient_id := v_patients[1 + ((v_day_idx * 10 + v_prof_rank * 5 + v_slot) % v_num_patients)];

                    -- Anticipación realista variada por clínica/servicio (entre 4 y 168 horas)
                    v_antic_hours := 4 + ((v_prof.clinicid * 11 + v_prof.clinicserviceid * 7 + floor(random() * 140)::INT) % 164);
                    v_created_ts := v_start_ts - make_interval(hours => v_antic_hours);

                    v_rand := random();
                    v_cancel_reason := NULL;

                    IF v_rand < (v_absent_cut - 0.12) THEN
                        v_status_id := 2; -- atendida
                        v_version := 2;
                        v_updated_ts := v_end_ts + INTERVAL '10 minutes';
                    ELSIF v_rand < v_absent_cut THEN
                        v_status_id := 3; -- ausente
                        v_version := 2;
                        v_updated_ts := v_end_ts + INTERVAL '15 minutes';
                    ELSIF v_rand < v_cancel_cut THEN
                        v_status_id := 4; -- cancelada
                        v_version := 2;
                        v_updated_ts := v_start_ts - INTERVAL '3 hours';
                        v_cancel_reason := CASE (v_day_idx + v_slot) % 4
                            WHEN 0 THEN 'Solicitud del paciente'
                            WHEN 1 THEN 'Conflicto de horario laboral'
                            WHEN 2 THEN 'Reagendamiento personal'
                            ELSE 'Inconveniente de transporte'
                        END;
                    ELSIF v_rand < v_reprog_cut THEN
                        v_status_id := 5; -- reprogramada (genera también nueva cita vinculada)
                        v_version := 2;
                        v_updated_ts := v_start_ts - INTERVAL '12 hours';
                    ELSE
                        v_status_id := 1; -- reservada
                        v_version := 1;
                        v_updated_ts := v_created_ts;
                    END IF;

                    INSERT INTO appointments (
                        clinicpatientid,
                        clinicid,
                        clinicprofessionalid,
                        clinicserviceid,
                        appointmentstatusid,
                        date,
                        enddatetime,
                        cancellationreason,
                        auditpersonid,
                        createdat,
                        updatedat,
                        version,
                        previousappointmentid,
                        isblocked
                    )
                    VALUES (
                        v_patient_id,
                        v_prof.clinicid,
                        v_prof.clinicprofessionalid,
                        v_prof.clinicserviceid,
                        v_status_id,
                        v_start_ts,
                        v_end_ts,
                        v_cancel_reason,
                        v_audit_user,
                        v_created_ts,
                        v_updated_ts,
                        v_version,
                        NULL,
                        FALSE
                    )
                    RETURNING appointmentid INTO v_orig_id;

                    v_inserted := v_inserted + 1;

                    -- Si la cita original fue reprogramada (estado 5), crear la nueva cita vinculada (+60 min)
                    IF v_status_id = 5 THEN
                        v_rand_follow := random();
                        IF v_rand_follow < 0.65 THEN
                            v_follow_status := 2; -- atendida
                        ELSIF v_rand_follow < 0.80 THEN
                            v_follow_status := 3; -- ausente
                        ELSIF v_rand_follow < 0.90 THEN
                            v_follow_status := 4; -- cancelada
                        ELSE
                            v_follow_status := 1; -- reservada
                        END IF;

                        INSERT INTO appointments (
                            clinicpatientid,
                            clinicid,
                            clinicprofessionalid,
                            clinicserviceid,
                            appointmentstatusid,
                            date,
                            enddatetime,
                            cancellationreason,
                            auditpersonid,
                            createdat,
                            updatedat,
                            version,
                            previousappointmentid,
                            isblocked
                        )
                        VALUES (
                            v_patient_id,
                            v_prof.clinicid,
                            v_prof.clinicprofessionalid,
                            v_prof.clinicserviceid,
                            v_follow_status,
                            v_start_ts + INTERVAL '60 minutes',
                            v_start_ts + INTERVAL '60 minutes' + make_interval(mins => v_prof.duration),
                            CASE WHEN v_follow_status = 4 THEN 'Cancelada tras reprogramación' ELSE NULL END,
                            v_audit_user,
                            v_updated_ts, -- propia fecha de creación (cuando se reprogramó)
                            CASE WHEN v_follow_status = 1 THEN v_updated_ts ELSE v_start_ts + INTERVAL '2 hours' END,
                            CASE WHEN v_follow_status = 1 THEN 1 ELSE 2 END,
                            v_orig_id,
                            FALSE
                        );

                        v_inserted := v_inserted + 1;
                    END IF;
                END LOOP;
            END IF;

            v_day := v_day + 1;
            v_day_idx := v_day_idx + 1;
        END LOOP;
    END LOOP;

    RAISE NOTICE '18-seeding-olap.sql completado: % citas sintéticas generadas (semilla 0.2026).', v_inserted;
END $$;
