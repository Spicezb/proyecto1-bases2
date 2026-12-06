SELECT
    dc.clinic_id,
    dc.clinic_name,

    df.fecha AS fecha_atencion,
    df.anio_mes,

    dp.profesional_sk,
    dp.professional_name AS profesional,

    ds.servicio_sk,
    ds.service_name AS servicio,

    SUM(
        CASE
            WHEN f.status_name = 'cancelada' THEN 1
            ELSE 0
        END
    ) AS citas_canceladas,

    SUM(
        CASE
            WHEN f.status_name IN (
                'reservada',
                'atendida',
                'ausente',
                'cancelada'
            ) THEN 1
            ELSE 0
        END
    ) AS citas_evaluadas,

    CASE
        WHEN SUM(
            CASE
                WHEN f.status_name IN (
                    'reservada',
                    'atendida',
                    'ausente',
                    'cancelada'
                ) THEN 1
                ELSE 0
            END
        ) = 0
        THEN CAST(NULL AS DOUBLE)

        ELSE
            100.0 *
            SUM(
                CASE
                    WHEN f.status_name = 'cancelada' THEN 1
                    ELSE 0
                END
            )
            /
            SUM(
                CASE
                    WHEN f.status_name IN (
                        'reservada',
                        'atendida',
                        'ausente',
                        'cancelada'
                    ) THEN 1
                    ELSE 0
                END
            )
    END AS tasa_cancelacion_pct

FROM default.fact_citas f

INNER JOIN default.dim_clinica dc
    ON f.clinica_sk = dc.clinica_sk

INNER JOIN default.dim_fecha df
    ON f.fecha_atencion_sk = df.fecha_sk

INNER JOIN default.dim_profesional dp
    ON f.profesional_sk = dp.profesional_sk

INNER JOIN default.dim_servicio ds
    ON f.servicio_sk = ds.servicio_sk

GROUP BY
    dc.clinic_id,
    dc.clinic_name,
    df.fecha,
    df.anio_mes,
    dp.profesional_sk,
    dp.professional_name,
    ds.servicio_sk,
    ds.service_name;