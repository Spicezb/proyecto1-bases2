"""Concurrencia real entre dos publicaciones Parquet sobre un warehouse aislado.

Ejecutar en airflow-scheduler:
    python /tmp/test_concurrencia_publicacion_real.py

NO escribe en /data/medicitas: copia las dimensiones/particiones a /tmp,
prepara dos lotes validados sintéticos y ejecuta dos procesos del publicador.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

DIMS = ("dim_clinica", "dim_servicio", "dim_profesional", "dim_fecha")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")


def fingerprint(spark, path: Path) -> tuple[int, str]:
    spark.catalog.refreshByPath(str(path))
    df = spark.read.parquet(str(path))
    rows = sorted(df.toJSON().collect())
    return len(rows), hashlib.sha256("\n".join(rows).encode()).hexdigest()


def run(cmd: list[str], env: dict, timeout: int = 50) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, env=env, capture_output=True, text=True,
                          check=False, timeout=timeout)


def summary(proc: subprocess.CompletedProcess, name: str) -> None:
    print(f"\n[{name}] exit_code={proc.returncode}")
    for line in (proc.stdout + "\n" + proc.stderr).splitlines():
        if any(word in line for word in ("Error en publicación", "COMPLETED", "mutex", "ACQUIRED", "PUBLISHING")):
            print(line[:300])


def test(jobs_dir: Path, config: Path, production_root: Path) -> None:
    check((jobs_dir / "publish_warehouse.py").is_file(), "Falta el publicador")
    check(config.is_file(), "No se encuentra etl_config.json")
    check(not (production_root / "control" / "publishing.lock").exists(),
          "Hay publicación productiva pendiente; ejecutar esta prueba cuando no haya DAG activo")
    prod_wh = production_root / "warehouse"
    fact_root = prod_wh / "fact_citas"
    parts = sorted(p.name.partition("=")[2] for p in fact_root.iterdir()
                   if p.is_dir() and p.name.startswith("anio_mes="))[:2]
    check(len(parts) == 2, "Se necesitan dos particiones existentes")
    for dim in DIMS:
        check((prod_wh / dim).is_dir(), f"Falta dimensión productiva {dim}")

    from pyspark.sql import SparkSession, functions as F
    spark = (SparkSession.builder.master("local[*]")
             .appName("MediCitas_concurrencia_real")
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.ui.enabled", "false").getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    print("CA CONCURRENCIA REAL: dos publicadores, mismos meses, distinto contenido")
    print("Particiones compartidas:", parts)
    print("Origen productivo SOLO LECTURA:", production_root)

    try:
        prod_paths = {dim: prod_wh / dim for dim in DIMS}
        prod_paths.update({f"fact_{p}": fact_root / f"anio_mes={p}" for p in parts})
        prod_before = {name: fingerprint(spark, p) for name, p in prod_paths.items()}

        with tempfile.TemporaryDirectory(prefix="medicitas_concurrencia_real_") as folder:
            root = Path(folder).resolve()
            check(root != production_root.resolve(), "Directorio de prueba inseguro")
            wh = root / "warehouse"
            ctl = root / "control"
            ctl.mkdir(parents=True)
            baseline = {"batches": {"baseline": {"status": "APPLIED"}},
                        "last_applied_batch_id": "baseline"}
            state_path = ctl / "load_state.json"
            write_json(state_path, baseline)

            for dim in DIMS:
                shutil.copytree(prod_wh / dim, wh / dim)
            for p in parts:
                shutil.copytree(fact_root / f"anio_mes={p}",
                                wh / "fact_citas" / f"anio_mes={p}")

            a = "batch_concurrencia_A_" + uuid.uuid4().hex[:8]
            b = "batch_concurrencia_B_" + uuid.uuid4().hex[:8]
            expected = {}
            for bid, inc in ((a, 1), (b, 2)):
                stage = root / "staging" / bid
                for dim in DIMS:
                    shutil.copytree(prod_wh / dim, stage / dim)
                for p in parts:
                    original = spark.read.parquet(str(fact_root / f"anio_mes={p}"))
                    check("version" in original.columns, "Falta columna version")
                    target = stage / "fact_citas" / f"anio_mes={p}"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    original.withColumn("version", F.col("version") + F.lit(inc))\
                        .coalesce(1).write.mode("overwrite").parquet(str(target))
                write_json(stage / "staging_manifest.json", {
                    "batch_id": bid, "status": "STAGED", "validation_status": "PASSED",
                    "affected_partitions": parts,
                    "metrics": {"synthetic_concurrency_test_only": True},
                })
                expected[bid] = {p: fingerprint(spark, stage / "fact_citas" / f"anio_mes={p}")
                                 for p in parts}
            check(expected[a] != expected[b], "Los lotes no son distinguibles")

            env = os.environ.copy()
            env["ETL_CONFIG_PATH"] = str(config)
            env["DATALAKE_PATH"] = str(root)
            publisher = str(jobs_dir / "publish_warehouse.py")
            marker = root / "first_writer_active.flag"
            # El lanzador modifica solo la PRIMERA ejecución y señala cuándo
            # esta ya pasó la adquisición de los bloqueos y va a escribir.
            launcher = root / "slow_publisher.py"
            launcher.write_text(
                "import sys,time\n"
                f"sys.path.insert(0,{str(jobs_dir)!r})\n"
                "import publish_warehouse as p\n"
                "real_replace=p._replace_directory_safely\n"
                "first=[True]\n"
                "def slow_replace(*args,**kwargs):\n"
                "    if first[0]:\n"
                "        first[0]=False\n"
                f"        open({str(marker)!r},'w').write('writing')\n"
                "        time.sleep(4)\n"
                "    return real_replace(*args,**kwargs)\n"
                "p._replace_directory_safely=slow_replace\n"
                f"print(p.publish_batch({a!r})['status'])\n",
                encoding="utf-8",
            )
            proc_a = subprocess.Popen([sys.executable, "-u", str(launcher)],
                                      env=env, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic() + 18
                while not marker.exists() and proc_a.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                check(marker.exists(), "Primer publicador no llegó a escribir (verificar errores)")
                check((ctl / "publishing.lock").exists(), "No existe publishing.lock durante escritura")
                print("[OK] Publicador A tiene bloqueo y está escribiendo una dimensión")

                result_b = run([sys.executable, "-u", publisher, "--batch-id", b], env)
                summary(result_b, "B concurrente")
                check(result_b.returncode != 0, "B publicó en paralelo: exclusión mutua rota")
                check("publishing.mutex" in result_b.stderr + result_b.stdout,
                      "B falló por una razón distinta del mutex")
                check(read_json(state_path) == baseline,
                      "load_state avanzó durante una publicación aún incompleta")
                print("[OK] B rechazado por mutex; checkpoint no avanzó durante la publicación")
                out_a, err_a = proc_a.communicate(timeout=35)
                check(proc_a.returncode == 0,
                      f"El publicador A falló:\n{out_a}\n{err_a}")
            finally:
                if proc_a.poll() is None:
                    proc_a.kill()
                    proc_a.communicate(timeout=5)

            check(not (ctl / "publishing.lock").exists(), "A dejó publishing.lock activo")
            check(read_json(state_path)["last_applied_batch_id"] == a,
                  "El checkpoint no refleja solo el lote A")
            check(b not in read_json(state_path)["batches"],
                  "B fue registrado como aplicado pese al rechazo")
            for p in parts:
                check(fingerprint(spark, wh / "fact_citas" / f"anio_mes={p}") == expected[a][p],
                      f"Partición {p} incorrecta después de A")
            print("[OK] Solo A aplicado: ambas particiones correctas, B ausente de load_state")

            # Después de terminar A, el mismo lote rechazado debe poder
            # publicarse normalmente: no hay lock huérfano.
            retry_b = run([sys.executable, "-u", publisher, "--batch-id", b], env)
            summary(retry_b, "B reintento")
            check(retry_b.returncode == 0, "B no pudo publicar después de terminar A")
            check(not (ctl / "publishing.lock").exists(), "B dejó publishing.lock activo")
            state = read_json(state_path)
            check(state["last_applied_batch_id"] == b, "Checkpoint no avanzó a B")
            check(state["batches"][a]["status"] == "APPLIED", "Falta aplicación de A")
            check(state["batches"][b]["status"] == "APPLIED", "Falta aplicación de B")
            for p in parts:
                actual = fingerprint(spark, wh / "fact_citas" / f"anio_mes={p}")
                check(actual == expected[b][p], f"Partición {p} no coincide con B")
            facts = spark.read.parquet(str(wh / "fact_citas"))
            dup = facts.groupBy("clinic_id", "appointment_id").count()\
                .filter(F.col("count") > 1).count()
            check(dup == 0, f"Hay {dup} claves duplicadas")
            print("[OK] B reintentado: checkpoint correcto, datos de B y cero duplicados")

        prod_after = {name: fingerprint(spark, p) for name, p in prod_paths.items()}
        check(prod_before == prod_after, "¡Los datos productivos cambiaron!")
        print("[OK] Warehouse productivo intacto")
        print("\nCONCURRENCIA PUBLICACION REAL PASSED: exclusión, checkpoint, integridad y reintento")
    finally:
        spark.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs-dir", type=Path, default=Path("/opt/airflow/jobs"))
    parser.add_argument("--config", type=Path, default=Path("/opt/airflow/config/etl_config.json"))
    parser.add_argument("--production-data", type=Path, default=Path("/data/medicitas"))
    args = parser.parse_args()
    try:
        test(args.jobs_dir, args.config, args.production_data)
    except Exception as exc:
        print(f"CONCURRENCIA PUBLICACION REAL FAILED: {exc}", file=sys.stderr)
        sys.exit(1)


# Script CLI ejecutable con `python test_concurrencia_publicacion_real.py` (evita error de fixture en pytest)
test.__test__ = False
