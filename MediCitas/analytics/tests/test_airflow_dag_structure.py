"""Comprueba estructura del DAG sin depender de instalar Airflow fuera de Docker."""

import runpy
import sys
import types
from pathlib import Path
from unittest.mock import patch


DAG_FILE = Path(__file__).resolve().parents[1] / "dags" / "medicitas_olap.py"


class FakeDAG:
    instance = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.tasks = {}
        self.edges = []
        FakeDAG.instance = self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOperator:
    def __init__(self, **kwargs):
        self.task_id = kwargs["task_id"]
        self.kwargs = kwargs
        FakeDAG.instance.tasks[self.task_id] = self

    def __rshift__(self, other):
        FakeDAG.instance.edges.append((self.task_id, other.task_id))
        return other


def load_dag():
    airflow = types.ModuleType("airflow")
    airflow.DAG = FakeDAG
    airflow_ops = types.ModuleType("airflow.operators")
    airflow_python = types.ModuleType("airflow.operators.python")
    airflow_python.PythonOperator = FakeOperator
    with patch.dict(sys.modules, {
        "airflow": airflow,
        "airflow.operators": airflow_ops,
        "airflow.operators.python": airflow_python,
    }):
        return runpy.run_path(str(DAG_FILE))


def test_dag_contiene_seis_tareas_en_orden():
    load_dag()
    dag = FakeDAG.instance
    assert dag.kwargs["max_active_runs"] == 1
    assert dag.kwargs["catchup"] is False
    assert list(dag.tasks) == [
        "extract_lote",
        "validate_raw",
        "transform_spark",
        "validate_staging",
        "publish_warehouse",
        "register_hive_catalog",
    ]
    assert dag.edges == [
        ("extract_lote", "validate_raw"),
        ("validate_raw", "transform_spark"),
        ("transform_spark", "validate_staging"),
        ("validate_staging", "publish_warehouse"),
        ("publish_warehouse", "register_hive_catalog"),
    ]


def test_falla_si_no_existe_batch_id():
    funcs = load_dag()
    class Ti:
        def xcom_pull(self, task_ids):
            return None
    try:
        funcs["_run_job"]("validate_raw.py", ti=Ti())
    except RuntimeError as exc:
        assert "batch_id" in str(exc)
    else:
        raise AssertionError("Se esperaba rechazo por falta de batch_id")
