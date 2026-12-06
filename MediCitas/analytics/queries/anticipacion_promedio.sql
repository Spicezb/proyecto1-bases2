SELECT
    dc.clinic_id,
    dc.clinic_name,

    df.fecha AS fecha_atencion,
    df.anio_mes,

    dp.profesional_sk,
    dp.professional_name AS profesional,

    ds.servicio_sk,
    ds.service_name AS servicio,

    COUNT(*) AS citas_incluidas,

    AVG(f.anticipacion_horas) AS anticipacion_promedio_horas

FROM default.fact_citas f

INNER JOIN default.dim_clinica dc
    ON f.clinica_sk = dc.clinica_sk

INNER JOIN default.dim_fecha df
    ON f.fecha_atencion_sk = df.fecha_sk

INNER JOIN default.dim_profesional dp
    ON f.profesional_sk = dp.profesional_sk

INNER JOIN default.dim_servicio ds
    ON f.servicio_sk = ds.servicio_sk

WHERE
    f.status_name <> 'reprogramada'
    AND f.es_reprogramada = false

GROUP BY
    dc.clinic_id,
    dc.clinic_name,
    df.fecha,
    df.anio_mes,
    dp.profesional_sk,
    dp.professional_name,
    ds.servicio_sk,
    ds.service_name;