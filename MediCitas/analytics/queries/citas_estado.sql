SELECT
    f.clinic_id,
    dc.clinic_name,

    CAST(f.scheduled_start_at AS DATE) AS fecha_atencion,
    f.anio_mes,

    f.status_name AS estado,

    f.profesional_sk,
    dp.professional_name AS profesional,

    f.servicio_sk,
    ds.service_name AS servicio,

    COUNT(*) AS cantidad_citas

FROM default.fact_citas f

LEFT JOIN default.dim_clinica dc
    ON f.clinica_sk = dc.clinica_sk

LEFT JOIN default.dim_profesional dp
    ON f.profesional_sk = dp.profesional_sk

LEFT JOIN default.dim_servicio ds
    ON f.servicio_sk = ds.servicio_sk

GROUP BY
    f.clinic_id,
    dc.clinic_name,
    CAST(f.scheduled_start_at AS DATE),
    f.anio_mes,
    f.status_name,
    f.profesional_sk,
    dp.professional_name,
    f.servicio_sk,
    ds.service_name

ORDER BY
    fecha_atencion,
    estado;