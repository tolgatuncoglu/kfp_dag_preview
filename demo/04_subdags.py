"""Nested pipelines on Iris: pipelines used as components, including a sub-DAG inside a sub-DAG.

iris_subdags
├── prepare_data            (sub-DAG)
│   ├── load_iris_data
│   ├── engineer_features   (sub-DAG inside a sub-DAG)
│   │   ├── add_shape_features
│   │   └── add_log_features
│   └── split_data
├── train_and_score x3      (same sub-DAG reused for three model families)
│   ├── train_model
│   └── score_model
└── pick_winner
"""
from typing import NamedTuple

from kfp import dsl
from kfp.dsl import Dataset, Input, Metrics, Model, Output

IMAGE = 'python:3.11-slim'
PACKAGES = ['scikit-learn', 'pandas', 'joblib']


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def load_iris_data(dataset: Output[Dataset]):
    from sklearn.datasets import load_iris

    frame = load_iris(as_frame=True).frame
    frame.columns = ['sepal_length', 'sepal_width', 'petal_length', 'petal_width', 'species']
    frame.to_csv(dataset.path, index=False)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def add_shape_features(dataset: Input[Dataset], enriched: Output[Dataset]):
    import math

    import pandas as pd

    frame = pd.read_csv(dataset.path)
    frame['petal_ratio'] = frame['petal_length'] / frame['petal_width']
    frame['sepal_ratio'] = frame['sepal_length'] / frame['sepal_width']
    frame['petal_area'] = math.pi / 4 * frame['petal_length'] * frame['petal_width']
    frame.to_csv(enriched.path, index=False)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def add_log_features(dataset: Input[Dataset], skew_threshold: float, enriched: Output[Dataset]):
    """Add log1p of every numeric feature whose absolute skewness exceeds skew_threshold."""
    import numpy as np
    import pandas as pd

    frame = pd.read_csv(dataset.path)
    skew = frame.drop(columns='species').skew()
    skewed = list(skew[skew.abs() > skew_threshold].index)
    for column in skewed:
        frame[f'log_{column}'] = np.log1p(frame[column])
    frame.to_csv(enriched.path, index=False)
    print(f'log-transformed {skewed}; {frame.shape[1] - 1} features total')


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def split_data(
    dataset: Input[Dataset], train: Output[Dataset], test: Output[Dataset], test_size: float
):
    import pandas as pd
    from sklearn.model_selection import train_test_split

    frame = pd.read_csv(dataset.path)
    train_df, test_df = train_test_split(
        frame, test_size=test_size, random_state=0, stratify=frame['species']
    )
    train_df.to_csv(train.path, index=False)
    test_df.to_csv(test.path, index=False)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def train_model(train: Input[Dataset], model_name: str, model: Output[Model]):
    import joblib
    import pandas as pd
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.neighbors import KNeighborsClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    estimators = {
        'logistic_regression': LogisticRegression(max_iter=1000),
        'knn': KNeighborsClassifier(n_neighbors=7),
        'random_forest': RandomForestClassifier(n_estimators=200, random_state=0),
    }
    frame = pd.read_csv(train.path)
    clf = make_pipeline(StandardScaler(), estimators[model_name])
    clf.fit(frame.drop(columns='species'), frame['species'])
    joblib.dump(clf, model.path)
    model.metadata['model_name'] = model_name


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def score_model(model: Input[Model], test: Input[Dataset], metrics: Output[Metrics]) -> float:
    import joblib
    import pandas as pd
    from sklearn.metrics import accuracy_score

    frame = pd.read_csv(test.path)
    predicted = joblib.load(model.path).predict(frame.drop(columns='species'))
    accuracy = float(accuracy_score(frame['species'], predicted))
    metrics.log_metric('accuracy', accuracy)
    print(f'{model.metadata.get("model_name")}: accuracy={accuracy:.4f}')
    return accuracy


@dsl.component(base_image=IMAGE)
def pick_winner(logistic_regression: float, knn: float, random_forest: float) -> str:
    scores = {'logistic_regression': logistic_regression, 'knn': knn, 'random_forest': random_forest}
    for name, score in sorted(scores.items(), key=lambda kv: -kv[1]):
        print(f'{name:<20} {score:.4f}')
    winner = max(scores, key=scores.get)
    print(f'winner: {winner}')
    return winner


@dsl.pipeline
def engineer_features(dataset: Input[Dataset], skew_threshold: float) -> Dataset:
    """Innermost sub-DAG: chained feature engineering."""
    shape = add_shape_features(dataset=dataset)
    logs = add_log_features(dataset=shape.outputs['enriched'], skew_threshold=skew_threshold)
    return logs.outputs['enriched']


@dsl.pipeline
def prepare_data(test_size: float, skew_threshold: float) -> NamedTuple('Outputs', [('train', Dataset), ('test', Dataset)]):
    """Sub-DAG that itself contains a sub-DAG."""
    raw = load_iris_data()
    features = engineer_features(dataset=raw.outputs['dataset'], skew_threshold=skew_threshold)
    parts = split_data(dataset=features.output, test_size=test_size)
    outputs = NamedTuple('Outputs', [('train', Dataset), ('test', Dataset)])
    return outputs(train=parts.outputs['train'], test=parts.outputs['test'])


@dsl.pipeline
def train_and_score(train: Input[Dataset], test: Input[Dataset], model_name: str) -> float:
    trained = train_model(train=train, model_name=model_name)
    return score_model(model=trained.outputs['model'], test=test).outputs['Output']


@dsl.pipeline(name='iris-subdags')
def iris_subdags(test_size: float = 0.3, skew_threshold: float = 0.5):
    data = prepare_data(test_size=test_size, skew_threshold=skew_threshold)
    train, test = data.outputs['train'], data.outputs['test']
    lr = train_and_score(train=train, test=test, model_name='logistic_regression')
    knn = train_and_score(train=train, test=test, model_name='knn')
    rf = train_and_score(train=train, test=test, model_name='random_forest')
    pick_winner(logistic_regression=lr.output, knn=knn.output, random_forest=rf.output)
