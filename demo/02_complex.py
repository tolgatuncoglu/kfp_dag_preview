"""Control flow showcase on Iris: a feature-engineering and model bake-off.

- ExitHandler: a status report runs whether the pipeline succeeds or fails
- If/Else: stop early when the data-quality check fails
- Fan-out/fan-in: two feature engineering steps run in parallel, then merge
- ParallelFor + Collected: train four model families, gather their scores
- If/Elif/Else: promote, send for review, or reject the winner
"""
from typing import List, NamedTuple

from kfp import dsl
from kfp.dsl import Dataset, Input, Output

IMAGE = 'python:3.11-slim'
PACKAGES = ['scikit-learn', 'pandas', 'joblib']


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def load_iris_data(dataset: Output[Dataset]):
    from sklearn.datasets import load_iris

    frame = load_iris(as_frame=True).frame
    frame.columns = ['sepal_length', 'sepal_width', 'petal_length', 'petal_width', 'species']
    frame.to_csv(dataset.path, index=False)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def check_data_quality(dataset: Input[Dataset], min_rows: int) -> NamedTuple(
    'Outputs', [('passed', bool), ('report', str)]
):
    from collections import namedtuple

    import pandas as pd

    frame = pd.read_csv(dataset.path)
    problems = []
    if len(frame) < min_rows:
        problems.append(f'only {len(frame)} rows, need {min_rows}')
    if frame.isna().any().any():
        problems.append('missing values present')
    if (frame.drop(columns='species') <= 0).any().any():
        problems.append('non-positive measurements')
    if frame['species'].nunique() < 3:
        problems.append('fewer than 3 classes')
    report = '; '.join(problems) or f'{len(frame)} rows, {frame["species"].nunique()} classes, no issues'
    print(report)
    return namedtuple('Outputs', ['passed', 'report'])(not problems, report)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def ratio_features(dataset: Input[Dataset], features: Output[Dataset]):
    """Shape descriptors: petals of different species differ more in shape than size."""
    import pandas as pd

    frame = pd.read_csv(dataset.path)
    out = pd.DataFrame({
        'petal_ratio': frame['petal_length'] / frame['petal_width'],
        'sepal_ratio': frame['sepal_length'] / frame['sepal_width'],
        'petal_to_sepal_length': frame['petal_length'] / frame['sepal_length'],
    })
    out.to_csv(features.path, index=False)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def area_features(dataset: Input[Dataset], features: Output[Dataset]):
    """Approximate petal and sepal area as ellipses (pi/4 * length * width)."""
    import math

    import pandas as pd

    frame = pd.read_csv(dataset.path)
    out = pd.DataFrame({
        'petal_area': math.pi / 4 * frame['petal_length'] * frame['petal_width'],
        'sepal_area': math.pi / 4 * frame['sepal_length'] * frame['sepal_width'],
    })
    out.to_csv(features.path, index=False)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def merge_features(
    dataset: Input[Dataset], ratios: Input[Dataset], areas: Input[Dataset], merged: Output[Dataset]
):
    import pandas as pd

    frame = pd.concat(
        [pd.read_csv(dataset.path), pd.read_csv(ratios.path), pd.read_csv(areas.path)], axis=1
    )
    frame.to_csv(merged.path, index=False)
    print(f'{frame.shape[1] - 1} features: {list(frame.columns.drop("species"))}')


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def train_candidate(dataset: Input[Dataset], model_name: str, seed: int) -> str:
    """5-fold cross-validated accuracy for one model family. Returns 'name=score'."""
    import pandas as pd
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import StratifiedKFold, cross_val_score
    from sklearn.neighbors import KNeighborsClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.svm import SVC

    estimators = {
        'logistic_regression': LogisticRegression(max_iter=1000),
        'knn': KNeighborsClassifier(n_neighbors=5),
        'svm_rbf': SVC(kernel='rbf', C=1.0),
        'random_forest': RandomForestClassifier(n_estimators=200, random_state=seed),
    }
    frame = pd.read_csv(dataset.path)
    clf = make_pipeline(StandardScaler(), estimators[model_name])
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
    scores = cross_val_score(clf, frame.drop(columns='species'), frame['species'], cv=cv)
    print(f'{model_name}: {scores.mean():.4f} +/- {scores.std():.4f}')
    return f'{model_name}={scores.mean():.6f}'


@dsl.component(base_image=IMAGE)
def leaderboard(results: List[str]) -> NamedTuple(
    'Outputs', [('best_model', str), ('best_accuracy', float)]
):
    from collections import namedtuple

    scores = {name: float(score) for name, score in (r.split('=') for r in results)}
    for rank, (name, score) in enumerate(sorted(scores.items(), key=lambda kv: -kv[1]), 1):
        print(f'{rank}. {name:<20} {score:.4f}')
    best = max(scores, key=scores.get)
    return namedtuple('Outputs', ['best_model', 'best_accuracy'])(best, scores[best])


@dsl.component(base_image=IMAGE)
def promote_model(model_name: str, accuracy: float):
    print(f'PROMOTED {model_name} (cv accuracy {accuracy:.4f})')


@dsl.component(base_image=IMAGE)
def request_review(model_name: str, accuracy: float):
    print(f'REVIEW NEEDED: {model_name} scored {accuracy:.4f}, below auto-promote bar')


@dsl.component(base_image=IMAGE)
def reject_model(model_name: str, accuracy: float):
    print(f'REJECTED: best model {model_name} only scored {accuracy:.4f}')


@dsl.component(base_image=IMAGE)
def halt(reason: str):
    print(f'HALTED: {reason}')


@dsl.component(base_image=IMAGE)
def status_report(status: dsl.PipelineTaskFinalStatus):
    print(f'pipeline {status.pipeline_job_resource_name} finished: {status.state}')
    if status.error_message:
        print(f'error: {status.error_message}')


@dsl.pipeline(name='iris-model-bakeoff')
def iris_model_bakeoff(min_rows: int = 100, seed: int = 7):
    report = status_report()
    with dsl.ExitHandler(report):
        data = load_iris_data()
        quality = check_data_quality(dataset=data.outputs['dataset'], min_rows=min_rows)

        with dsl.If(quality.outputs['passed'] == True):  # noqa: E712
            ratios = ratio_features(dataset=data.outputs['dataset'])
            areas = area_features(dataset=data.outputs['dataset'])
            merged = merge_features(
                dataset=data.outputs['dataset'],
                ratios=ratios.outputs['features'],
                areas=areas.outputs['features'],
            )

            with dsl.ParallelFor(
                ['logistic_regression', 'knn', 'svm_rbf', 'random_forest'], parallelism=2
            ) as model_name:
                candidate = train_candidate(
                    dataset=merged.outputs['merged'], model_name=model_name, seed=seed
                )

            board = leaderboard(results=dsl.Collected(candidate.output))
            best_model = board.outputs['best_model']
            best_accuracy = board.outputs['best_accuracy']

            with dsl.If(best_accuracy >= 0.95):
                promote_model(model_name=best_model, accuracy=best_accuracy)
            with dsl.Elif(best_accuracy >= 0.85):
                request_review(model_name=best_model, accuracy=best_accuracy)
            with dsl.Else():
                reject_model(model_name=best_model, accuracy=best_accuracy)
        with dsl.Else():
            halt(reason=quality.outputs['report'])
