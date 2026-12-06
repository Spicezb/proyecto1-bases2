"""CA4 (MediCitas): fallo controlado en extracción cruda y recuperación.

Ejecutar DENTRO de airflow-scheduler:
    python /tmp/test_ca4_recuperacion_extraccion.py

Esta prueba lee el OLTP con la cuenta ETL, pero escribe únicamente en un
DATALAKE_PATH temporal (no toca el checkpoint ni el warehouse del proyecto).
Verifica el fallo a mitad de escritura, el rechazo del lote incompleto y el
reintento exitoso con el mismo batch_id.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path


JOBS_DEFAULT = Path("/opt/airflow/jobs")
CONFIG_DEFAULT = Path("/opt/airflow/config/etl_config.json")
PRODUCTION_DATA_DEFAULT = Path("/data/medicitas")


class Ca4Failure(AssertionError):
    """La recuperación no cumplió alguna de las condiciones evaluadas."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise Ca4Failure(message)


def run_job(jobs_dir: Path, script: str, args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-u", str(jobs_dir / script), *args]
    result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    print(f"\n$ {script} {' '.join(args)}")
    print(f"exit_code={result.returncode}")
    if result.stdout.strip():
        print(result.stdout.strip())
    if result.stderr.strip():
        print(result.stderr.strip())
    return result


def load_json(file: Path) -> dict:
    with file.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def snapshot_control(root: Path) -> dict[str, bytes | None]:
    """Registrar checkpoint y estado de carga reales, sin modificarlos."""
    files = ("extract_checkpoint.json", "load_state.json")
    return {
        filename: (root / "control" / filename).read_bytes() if (root / "control" / filename).is_file() else None
        for filename in files
    }


def test_ca4(jobs_dir: Path, config_path: Path, production_data: Path) -> None:
    require((jobs_dir / "extract_oltp.py").is_file(), f"Falta {jobs_dir / 'extract_oltp.py'}")
    require((jobs_dir / "validate_raw.py").is_file(), f"Falta {jobs_dir / 'validate_raw.py'}")
    require(config_path.is_file(), f"Falta configuración ETL: {config_path}")

    production_before = snapshot_control(production_data)
    batch_id = "batch_ca4_" + uuid.uuid4().hex[:12]
    print("CA4: extracción fallida + reintento controlado")
    print("batch_id:", batch_id)
    print("Zona productiva protegida:", production_data)

    with tempfile.TemporaryDirectory(prefix="medicitas_ca4_") as temporary:
        test_data = Path(temporary)
        require(test_data.resolve() != production_data.resolve(), "La zona de prueba coincide con la productiva.")
        env = os.environ.copy()
        env["ETL_CONFIG_PATH"] = str(config_path)
        env["DATALAKE_PATH"] = str(test_data)

        raw_path = test_data / "raw"
        incomplete = raw_path / (batch_id + "._tmp")
        complete = raw_path / batch_id
        checkpoint = test_data / "control" / "extract_checkpoint.json"
        load_state = test_data / "control" / "load_state.json"

        # Fase A: falla después de escribir appointments.jsonl, antes del manifiesto.
        failed = run_job(
            jobs_dir,
            "extract_oltp.py",
            ["--mode", "initial", "--batch-id", batch_id, "--simulate-crash-mid-write"],
            env,
        )
        require(failed.returncode != 0, "La extracción simulada debía fallar.")
        require("Interrupción simulada" in (failed.stdout + failed.stderr), "El fallo no fue la interrupción simulada esperada.")
        require(incomplete.is_dir(), "No quedó el directorio ._tmp del lote incompleto.")
        require((incomplete / "appointments.jsonl").is_file(), "No se había empezado a escribir el lote.")
        require(not complete.exists(), "El lote incompleto fue publicado como final.")
        require(not checkpoint.exists(), "El checkpoint avanzó después de una extracción fallida.")
        require(not load_state.exists(), "El estado de carga cambió después de una extracción fallida.")
        print("\n[OK] Falla controlada: lote incompleto, sin READY ni checkpoint avanzado.")

        # Fase B: un lote parcial no debe pasar la validación.
        invalid = run_job(jobs_dir, "validate_raw.py", ["--batch-id", batch_id], env)
        require(invalid.returncode != 0, "El validador aceptó un lote ._tmp.")
        print("\n[OK] El validador rechaza la extracción incompleta.")

        # Fase C: mismo batch_id, misma zona de datos, sin borrar el checkpoint del sistema.
        retry = run_job(jobs_dir, "extract_oltp.py", ["--mode", "initial", "--batch-id", batch_id], env)
        require(retry.returncode == 0, "El reintento de extracción falló.")
        require(not incomplete.exists(), "El directorio temporal huérfano no se limpió.")
        require(complete.is_dir(), "El reintento no creó el lote final.")
        require((complete / "manifest.json").is_file(), "Falta el manifiesto final.")

        manifest = load_json(complete / "manifest.json")
        require(manifest.get("status") == "READY", "El lote recuperado no está READY.")
        require(manifest.get("batch_id") == batch_id, "El manifiesto tiene un batch_id distinto.")

        valid = run_job(jobs_dir, "validate_raw.py", ["--batch-id", batch_id], env)
        require(valid.returncode == 0, "El lote recuperado no pasó validate_raw.")
        require(checkpoint.is_file(), "No se guardó el checkpoint después del reintento.")
        require(load_state.is_file(), "No se guardó el estado de carga después del reintento.")
        current = load_json(checkpoint)
        state = load_json(load_state)
        require(current.get("last_batch_id") == batch_id, "Checkpoint no apunta al lote recuperado.")
        require(state.get("batches", {}).get(batch_id, {}).get("status") == "EXTRACTED", "Falta el registro EXTRACTED del lote.")
        require(not (test_data / "warehouse").exists(), "La prueba escribió datos en un warehouse.")
        print("\n[OK] Reintento completo, validado y registrado antes de avanzar el checkpoint.")
        print("Conteos del lote recuperado:", json.dumps(manifest.get("row_counts"), ensure_ascii=False))

    # El entorno temporal fue borrado al terminar: confirmar checkpoints reales intactos.
    production_after = snapshot_control(production_data)
    require(production_before == production_after, "El checkpoint o load_state REAL cambió durante CA4: revisar concurrencia.")
    print("[OK] Checkpoint y load_state productivos sin modificaciones.")
    print("\nCA4 EXTRACCIÓN PASSED: fallo, rechazo, recuperación y aislamiento comprobados.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Prueba CA4: recuperación de extracción MediCitas")
    parser.add_argument("--jobs-dir", type=Path, default=JOBS_DEFAULT)
    parser.add_argument("--config", type=Path, default=CONFIG_DEFAULT)
    parser.add_argument("--production-data", type=Path, default=PRODUCTION_DATA_DEFAULT)
    args = parser.parse_args()
    try:
        test_ca4(args.jobs_dir, args.config, args.production_data)
        return 0
    except (Ca4Failure, OSError, subprocess.SubprocessError) as exc:
        print("\nCA4 EXTRACCIÓN FAILED:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())


# Script CLI ejecutable con `python test_ca4_recuperacion_extraccion.py` (evita error de fixture en pytest)
test_ca4.__test__ = False
