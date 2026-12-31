"""Run a demo pipeline on this machine with KFP's local runner (no cluster, no Docker).

    python demo/run_local.py demo/03_ml_training.py digits_svm_training

Needs kfp, scikit-learn, pandas and joblib in the current Python environment.
Outputs (datasets, models, metrics) are written under demo/local_outputs/.
"""
import importlib.util
import pathlib
import sys

from kfp import local

path, pipeline_name = sys.argv[1], sys.argv[2]
local.init(
    runner=local.SubprocessRunner(use_venv=False),
    pipeline_root=str(pathlib.Path(__file__).parent / 'local_outputs'),
)
spec = importlib.util.spec_from_file_location('demo_pipeline', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
getattr(module, pipeline_name)()
