
WITH citas_agrupadas AS (
    SELECT
        clinic_id,
        clinica_sk,
        CAST(scheduled_start_at AS DATE) AS fecha_atencion,
        anio_mes,
        status_name AS estado,
        profesional_sk,
        servicio_sk,
        COUNT(*) AS cantidad_citas
    FROM default.fact_citas
    GROUP BY
        clinic_id,
        clinica_sk,
        CAST(scheduled_start_at AS DATE),
        anio_mes,
        status_name,
        profesional_sk,
        servicio_sk
)

SELECT
    f.clinic_id,
    dc.clinic_name,
    f.fecha_atencion,
    f.anio_mes,
    f.estado,
    f.profesional_sk,
    dp.professional_name AS profesional,
    f.servicio_sk,
    ds.service_name AS servicio,
    f.cantidad_citas

FROM citas_agrupadas f

LEFT JOIN default.dim_clinica dc
    ON f.clinica_sk = dc.clinica_sk

LEFT JOIN default.dim_profesional dp
    ON f.profesional_sk = dp.profesional_sk

LEFT JOIN default.dim_servicio ds
    ON f.servicio_sk = ds.servicio_sk

ORDER BY
    fecha_atencion,
    estado;
