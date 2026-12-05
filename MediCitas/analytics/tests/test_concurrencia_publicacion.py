"""Diagnóstico de exclusión mutua entre dos publicadores (sin tocar producción).

Ejecutar dentro del contenedor airflow-scheduler:
    python /tmp/test_concurrencia_publicacion.py

Ambos procesos compiten por un publishing.lock alojado en un directorio temporal.
Se amplía artificialmente la ventana entre leer el lock y escribirlo para
reproducir de forma determinista posibles condiciones de carrera (TOCTOU).
Una implementación segura debe admitir exactamente un proceso.
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
from pathlib import Path
import queue
import sys
import tempfile
import time

jobs_dir = Path("/opt/airflow/jobs")
if not jobs_dir.is_dir():  # Permite verificar también contra la copia de desarrollo.
    jobs_dir = Path(__file__).resolve().parent / "etl_check"
sys.path.insert(0, str(jobs_dir))


def contender(start, results, lock_path_str: str, batch_id: str) -> None:
    import publish_warehouse

    lock_path = Path(lock_path_str)
    original_read_json = publish_warehouse.read_json

    def delayed_read(path, default=None):
        value = original_read_json(path, default=default)
        # Ampliar deliberadamente la ventana solo si el lock aún no existía.
        if Path(path) == lock_path and value is None:
            time.sleep(0.35)
        return value

    publish_warehouse.read_json = delayed_read
    if not start.wait(timeout=6):
        results.put(("ERROR", batch_id, "No llegó la señal de inicio"))
        return
    try:
        publish_warehouse._acquire_lock(lock_path, batch_id)
    except Exception as exc:
        results.put(("REJECTED", batch_id, str(exc)))
    else:
        results.put(("ACQUIRED", batch_id, ""))


def main() -> int:
    ctx = mp.get_context("fork")  # Linux del contenedor Airflow.
    with tempfile.TemporaryDirectory(prefix="medicitas_lock_test_") as tmp:
        lock_path = Path(tmp) / "publishing.lock"
        start = ctx.Event()
        results = ctx.Queue()
        ids = ("lote_concurrente_A", "lote_concurrente_B")
        processes = [
            ctx.Process(target=contender, args=(start, results, str(lock_path), bid))
            for bid in ids
        ]
        for process in processes:
            process.start()
        start.set()
        for process in processes:
            process.join(timeout=9)
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=3)
                print("ERROR: un proceso quedó bloqueado.")
                return 2
        try:
            outcomes = [results.get(timeout=3) for _ in processes]
        except queue.Empty:
            print("ERROR: faltan resultados de los procesos.")
            return 2

        print("PRUEBA DE CONCURRENCIA: publicación en directorio temporal")
        for outcome, batch_id, message in outcomes:
            print(f"- {batch_id}: {outcome}" + (f" ({message})" if message else ""))
        if lock_path.exists():
            with lock_path.open(encoding="utf-8") as fh:
                saved = json.load(fh)
            print("Lock final:", saved.get("batch_id"))
        acquired = sum(state == "ACQUIRED" for state, _, _ in outcomes)
        rejected = sum(state == "REJECTED" for state, _, _ in outcomes)
        print(f"Admitidos: {acquired}; Rechazados: {rejected}")
        if acquired == 1 and rejected == 1:
            print("CONCURRENCIA LOCK PASSED: solo un publicador obtiene el lock.")
            return 0
        if acquired == 2:
            print("CONCURRENCIA LOCK FAILED: ambos procesos obtuvieron el lock (condición de carrera).")
            print("Se requiere una adquisición exclusiva/atómica antes de publicar en paralelo.")
            return 1
        print("CONCURRENCIA LOCK FAILED: resultados distintos de un admitido y un rechazado.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
