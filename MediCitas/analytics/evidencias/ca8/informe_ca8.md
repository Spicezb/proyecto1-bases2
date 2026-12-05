# CA8 – Experimento de optimización Spark SQL

## Objetivo
Comparar una consulta que filtra por `date_format(scheduled_start_at, 'yyyy-MM')` con una consulta semánticamente equivalente que filtra por `anio_mes`, la partición física de los archivos Parquet. La hipótesis es que la segunda evita leer particiones fuera del mes solicitado.

## Condiciones reproducibles
- Datos exclusivamente sintéticos, con **600,000 citas**, **semilla 2026**, tres clínicas y tres especialidades.
- Periodos presentes: 2026-10, 2026-11, 2026-12, 2027-01, 2027-02. Mes consultado: **2026-12**.
- Spark **3.5.3**, `local[2]`, `spark.sql.shuffle.partitions=4`, AQE desactivado, zona horaria UTC.
- **3 mediciones por variante**, tras un calentamiento por cada una, alternando el orden de las variantes entre rondas.
- No se usó `.cache()` ni `.persist()` en el dataset; la caché del sistema operativo y el JIT de JVM pueden influir aunque las condiciones sean iguales.
- Dataset aislado: `/data/medicitas/benchmarks/ca8/datos_sinteticos`. El ETL y warehouse oficial no se modifican.

## Resultados medidos
| Ronda | Variante | Tiempo (s) | Resultado equivalente |
|---|---|---:|---|
| 1 | inicial | 0.2239 | Sí |
| 1 | optimizada | 0.1586 | Sí |
| 2 | optimizada | 0.1241 | Sí |
| 2 | inicial | 0.1581 | Sí |
| 3 | inicial | 0.1681 | Sí |
| 3 | optimizada | 0.1190 | Sí |

Mediana inicial: **0.1681 s**. Mediana optimizada: **0.1241 s**. Speedup (inicial/optimizada): **1.355×**.

Dispersión (desviación estándar): inicial **0.0355 s**; optimizada **0.0216 s**. Todos los resultados fueron **idénticos**.

## Evidencia y análisis
Se generaron `plan_inicial.txt`, `plan_optimizada.txt` y `resultados_ca8.json`. Verificar en los planes el filtro de particiones (`PartitionFilters`) de la variante optimizada. La mejora se atribuye a poda de particiones solo si el plan muestra esa poda y las mediciones la respaldan. Si el speedup es menor o igual a 1, reportarlo como **ausencia de mejora medida**, sin alterar los resultados.

**Limitaciones:** una máquina y un contenedor local, mediana de 3 muestras, carga sintética; pueden influir JIT, caché del sistema operativo, recursos de Docker y variación temporal. No se exige un speedup mínimo.

## Reproducción
`python /opt/airflow/jobs/benchmark_ca8.py --rows 600000 --seed 2026 --repeticiones 3 --mes 2026-12`
