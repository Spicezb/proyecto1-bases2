#!/usr/bin/env python3
"""CA8 / E2-12: benchmark reproducible de poda de particiones con Spark SQL.

Uso desde el contenedor airflow-scheduler:
  python /opt/airflow/jobs/benchmark_ca8.py --rows 600000 --seed 2026 --repeticiones 3

No modifica el warehouse oficial. Todos los datos sintéticos se guardan en
/data/medicitas/benchmarks/ca8.
"""

import argparse
import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import time

from pyspark.sql import SparkSession, functions as F


def parametros():
    p = argparse.ArgumentParser(description="Medición CA8: poda de particiones Parquet")
    p.add_argument("--rows", type=int, default=600_000, help="Cantidad de citas sintéticas")
    p.add_argument("--seed", type=int, default=2026, help="Semilla reproducible")
    p.add_argument("--repeticiones", type=int, default=3, help="Mediciones por variante (mínimo 3)")
    p.add_argument("--mes", default="2026-12", help="Mes que se analiza, YYYY-MM")
    p.add_argument("--salida", default="/data/medicitas/benchmarks/ca8")
    p.add_argument("--regenerar", action="store_true", help="Reconstruir solo el dataset CA8")
    return p.parse_args()


def crear_dataset(spark, ruta_datos, ruta_metadata, args):
    metadatos = {"rows": args.rows, "seed": args.seed, "format": "parquet", "partition": "anio_mes"}
    if ruta_datos.exists() and not args.regenerar:
        if not ruta_metadata.exists():
            raise RuntimeError("Existen datos sin metadatos. Usá --regenerar para reconstruir CA8.")
        previos = json.loads(ruta_metadata.read_text(encoding="utf-8"))
        if any(previos.get(k) != v for k, v in metadatos.items()):
            raise RuntimeError("El dataset existente usa parámetros distintos. Usá --regenerar.")
        print("Usando dataset sintético CA8 previamente generado.", flush=True)
        return

    if ruta_datos.exists():
        shutil.rmtree(ruta_datos)

    print(f"Generando {args.rows:,} citas sintéticas (semilla={args.seed})...", flush=True)
    inicio_epoch = int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp())
    identificador = F.col("id")
    desplazamiento_dias = F.pmod(identificador * F.lit(17) + F.lit(args.seed), F.lit(150))
    marca_epoch = F.lit(inicio_epoch) + desplazamiento_dias * F.lit(86400) + F.pmod(identificador, F.lit(8)) * F.lit(3600)
    nombres_estado = F.array(*[F.lit(v) for v in ("reservada", "atendida", "ausente", "cancelada", "reprogramada")])
    nombres_especialidad = F.array(*[F.lit(v) for v in ("medicina general", "pediatria", "dermatologia")])
    estados_indice = (F.pmod(identificador * F.lit(13) + F.lit(args.seed), F.lit(5)) + F.lit(1)).cast("int")
    especialidades_indice = (F.pmod(identificador * F.lit(11) + F.lit(args.seed), F.lit(3)) + F.lit(1)).cast("int")

    hechos = (
        spark.range(0, args.rows, 1, numPartitions=4)
        .select(
            (F.pmod(identificador * F.lit(7) + F.lit(args.seed), F.lit(3)) + F.lit(1)).cast("int").alias("clinic_id"),
            (identificador + F.lit(1)).alias("appointment_id"),
            F.element_at(nombres_estado, estados_indice).alias("status_name"),
            F.element_at(nombres_especialidad, especialidades_indice).alias("especialidad"),
            (F.lit(15) + F.pmod(identificador, F.lit(4)) * F.lit(15)).cast("int").alias("duracion_minutos"),
            F.from_unixtime(marca_epoch).cast("timestamp").alias("scheduled_start_at"),
        )
        .withColumn("anio_mes", F.date_format("scheduled_start_at", "yyyy-MM"))
    )
    hechos.repartition(5, "anio_mes").write.mode("overwrite").partitionBy("anio_mes").parquet(str(ruta_datos))
    ruta_metadata.write_text(json.dumps(metadatos, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Dataset CA8 escrito en:", ruta_datos, flush=True)


def plan_texto(df):
    salida = io.StringIO()
    with contextlib.redirect_stdout(salida):
        df.explain(mode="formatted")
    return salida.getvalue()


def ejecutar_consulta(spark, sql):
    inicio = time.perf_counter()
    # collect() materializa el resultado: no medimos solo la construcción perezosa del plan.
    registros = spark.sql(sql).collect()
    duracion = time.perf_counter() - inicio
    salida = [(int(r["clinic_id"]), str(r["status_name"]), int(r["total_citas"]), int(r["minutos"])) for r in registros]
    return duracion, sorted(salida)


def estadisticas(valores):
    return {
        "mediana_seg": statistics.median(valores),
        "promedio_seg": statistics.mean(valores),
        "minimo_seg": min(valores),
        "maximo_seg": max(valores),
        "desviacion_estandar_seg": statistics.stdev(valores) if len(valores) > 1 else 0.0,
    }


def main():
    args = parametros()
    if args.rows < 1_000 or args.repeticiones < 3:
        raise ValueError("Usá al menos 1000 filas y 3 ejecuciones por variante.")
    if len(args.mes) != 7 or args.mes[4] != "-":
        raise ValueError("--mes debe usar el formato YYYY-MM")
    raiz = Path(args.salida)
    raiz.mkdir(parents=True, exist_ok=True)
    datos = raiz / "datos_sinteticos"
    metadata = raiz / "dataset_metadata.json"

    spark = (
        SparkSession.builder.master("local[2]")
        .appName("MediCitas_CA8_Optimizacion_SQL")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.sql.adaptive.enabled", "false")
        .config("spark.sql.inMemoryColumnarStorage.compressed", "true")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    try:
        crear_dataset(spark, datos, metadata, args)
        df = spark.read.parquet(str(datos))
        df.createOrReplaceTempView("ca8_fact")
        total = df.count()
        periodos = sorted(r["anio_mes"] for r in df.select("anio_mes").distinct().collect())
        clinicas = sorted(r["clinic_id"] for r in df.select("clinic_id").distinct().collect())
        especialidades = sorted(r["especialidad"] for r in df.select("especialidad").distinct().collect())
        print(f"Filas={total:,}; clinicas={clinicas}; especialidades={especialidades}; periodos={periodos}", flush=True)
        if total != args.rows or len(clinicas) < 3 or len(periodos) < 3 or len(especialidades) < 3:
            raise AssertionError("El conjunto sintético no cubre el volumen/diversidad requeridos.")
        if args.mes not in periodos:
            raise ValueError(f"El mes {args.mes} no aparece en {periodos}")

        seleccion = "clinic_id, status_name, COUNT(*) AS total_citas, SUM(duracion_minutos) AS minutos"
        agrupacion = "GROUP BY clinic_id, status_name ORDER BY clinic_id, status_name"
        consultas = {
            "inicial": f"SELECT {seleccion} FROM ca8_fact WHERE date_format(scheduled_start_at, 'yyyy-MM') = '{args.mes}' {agrupacion}",
            "optimizada": f"SELECT {seleccion} FROM ca8_fact WHERE anio_mes = '{args.mes}' {agrupacion}",
        }
        for nombre, consulta in consultas.items():
            (raiz / f"plan_{nombre}.txt").write_text(plan_texto(spark.sql(consulta)), encoding="utf-8")

        # Ambas variantes se precalientan una vez. Después alternamos el orden por ronda.
        resultados_esperados = None
        for nombre in ("inicial", "optimizada"):
            _, resultado = ejecutar_consulta(spark, consultas[nombre])
            if resultados_esperados is None:
                resultados_esperados = resultado
            elif resultado != resultados_esperados:
                raise AssertionError("Las consultas NO producen resultados equivalentes.")
        print("Calentamiento completado; resultados idénticos.", flush=True)

        rondas = []
        tiempos = {"inicial": [], "optimizada": []}
        for n in range(args.repeticiones):
            orden = ("inicial", "optimizada") if n % 2 == 0 else ("optimizada", "inicial")
            for nombre in orden:
                segundos, resultado = ejecutar_consulta(spark, consultas[nombre])
                if resultado != resultados_esperados:
                    raise AssertionError(f"La variante {nombre} cambió su resultado en la ronda {n+1}")
                tiempos[nombre].append(segundos)
                rondas.append({"ronda": n+1, "variante": nombre, "segundos": round(segundos, 6), "resultado_igual": True})
                print(f"Ronda {n+1}/{args.repeticiones} | {nombre:10s} | {segundos:.4f} s | equivalente=SI", flush=True)

        resumen = {k: estadisticas(v) for k, v in tiempos.items()}
        aceleracion = resumen["inicial"]["mediana_seg"] / resumen["optimizada"]["mediana_seg"]
        registro = {
            "criterio": "CA8 / E2-12", "experimento": "Poda de particiones anio_mes frente a filtro date_format",
            "fecha_utc": datetime.now(timezone.utc).isoformat(),
            "filas": total, "semilla": args.seed, "mes": args.mes,
            "clinicas": clinicas, "especialidades": especialidades, "periodos": periodos,
            "spark_version": spark.version, "plataforma": platform.platform(),
            "cpus_del_contenedor": os.cpu_count(), "spark_master": "local[2]",
            "spark_shuffle_partitions": 4, "spark_adaptive_enabled": False,
            "repeticiones_por_variante": args.repeticiones,
            "warmup_por_variante": 1, "caching_spark_sql": "sin persist/cache explícito",
            "dataset_path": str(datos), "consultas": consultas,
            "rondas": rondas, "estadisticas": resumen,
            "speedup_mediano": round(aceleracion, 4),
            "resultados_equivalentes": True, "resultados": resultados_esperados,
        }
        (raiz / "resultados_ca8.json").write_text(json.dumps(registro, indent=2, ensure_ascii=False), encoding="utf-8")

        tabla = "\n".join(
            f"| {item['ronda']} | {item['variante']} | {item['segundos']:.4f} | Sí |" for item in rondas
        )
        informe = f"""# CA8 – Experimento de optimización Spark SQL

## Objetivo
Comparar una consulta que filtra por `date_format(scheduled_start_at, 'yyyy-MM')` con una consulta semánticamente equivalente que filtra por `anio_mes`, la partición física de los archivos Parquet. La hipótesis es que la segunda evita leer particiones fuera del mes solicitado.

## Condiciones reproducibles
- Datos exclusivamente sintéticos, con **{total:,} citas**, **semilla {args.seed}**, tres clínicas y tres especialidades.
- Periodos presentes: {', '.join(periodos)}. Mes consultado: **{args.mes}**.
- Spark **{spark.version}**, `local[2]`, `spark.sql.shuffle.partitions=4`, AQE desactivado, zona horaria UTC.
- **{args.repeticiones} mediciones por variante**, tras un calentamiento por cada una, alternando el orden de las variantes entre rondas.
- No se usó `.cache()` ni `.persist()` en el dataset; la caché del sistema operativo y el JIT de JVM pueden influir aunque las condiciones sean iguales.
- Dataset aislado: `{datos}`. El ETL y warehouse oficial no se modifican.

## Resultados medidos
| Ronda | Variante | Tiempo (s) | Resultado equivalente |
|---|---|---:|---|
{tabla}

Mediana inicial: **{resumen['inicial']['mediana_seg']:.4f} s**. Mediana optimizada: **{resumen['optimizada']['mediana_seg']:.4f} s**. Speedup (inicial/optimizada): **{aceleracion:.3f}×**.

Dispersión (desviación estándar): inicial **{resumen['inicial']['desviacion_estandar_seg']:.4f} s**; optimizada **{resumen['optimizada']['desviacion_estandar_seg']:.4f} s**. Todos los resultados fueron **idénticos**.

## Evidencia y análisis
Se generaron `plan_inicial.txt`, `plan_optimizada.txt` y `resultados_ca8.json`. Verificar en los planes el filtro de particiones (`PartitionFilters`) de la variante optimizada. La mejora se atribuye a poda de particiones solo si el plan muestra esa poda y las mediciones la respaldan. Si el speedup es menor o igual a 1, reportarlo como **ausencia de mejora medida**, sin alterar los resultados.

**Limitaciones:** una máquina y un contenedor local, mediana de {args.repeticiones} muestras, carga sintética; pueden influir JIT, caché del sistema operativo, recursos de Docker y variación temporal. No se exige un speedup mínimo.

## Reproducción
`python /opt/airflow/jobs/benchmark_ca8.py --rows {args.rows} --seed {args.seed} --repeticiones {args.repeticiones} --mes {args.mes}`
"""
        (raiz / "informe_ca8.md").write_text(informe, encoding="utf-8")
        print("\n=== RESUMEN CA8 ===", flush=True)
        print(f"Mediana inicial: {resumen['inicial']['mediana_seg']:.4f} s", flush=True)
        print(f"Mediana optimizada: {resumen['optimizada']['mediana_seg']:.4f} s", flush=True)
        print(f"Speedup: {aceleracion:.3f}x", flush=True)
        print("Resultados equivalentes: SI", flush=True)
        print("Archivos:", raiz / "informe_ca8.md", ",", raiz / "resultados_ca8.json", flush=True)
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
