# Demo pipelines

Temporary KFP v2 examples for showing the DAG preview. Every component does real scikit-learn work on bundled datasets (no downloads).

| File | Pipeline | Dataset | Shows |
|---|---|---|---|
| `01_simple.py` | `iris_simple` | Iris | Linear DAG: load, stratified split, logistic regression, evaluate |
| `02_complex.py` | `iris_model_bakeoff` | Iris | `ExitHandler`, `If`/`Else` quality gate, parallel feature engineering fan-in, `ParallelFor` over 4 models + `Collected`, `If`/`Elif`/`Else` promotion |
| `03_ml_training.py` | `digits_svm_training` | 8x8 digits (MNIST-style) | Validation, train-only scaler+PCA, SVM grid search in `ParallelFor`, held-out evaluation with confusion matrix, packaging + smoke test |
| `04_subdags.py` | `iris_subdags` | Iris | Pipelines as components, a sub-DAG inside a sub-DAG, one sub-DAG reused 3 times |

`04_subdags.py` defines several pipelines; pick `iris_subdags` when the preview asks.

## Run locally

```sh
pip install 'kfp>=2,<3' scikit-learn pandas joblib
python demo/run_local.py demo/03_ml_training.py digits_svm_training
```

KFP 2.17's local runner can't resolve sub-fields of loop items (`item.c`) or pass artifacts into a nested pipeline that has no parameter inputs, so the demos avoid both patterns.
