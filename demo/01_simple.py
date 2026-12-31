"""Simple linear pipeline: classify Iris flowers with logistic regression.

load -> split -> train -> evaluate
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
    print(f'loaded {len(frame)} rows')


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def split_data(
    dataset: Input[Dataset],
    train: Output[Dataset],
    test: Output[Dataset],
    test_size: float,
    seed: int,
):
    import pandas as pd
    from sklearn.model_selection import train_test_split

    frame = pd.read_csv(dataset.path)
    train_df, test_df = train_test_split(
        frame, test_size=test_size, random_state=seed, stratify=frame['species']
    )
    train_df.to_csv(train.path, index=False)
    test_df.to_csv(test.path, index=False)
    print(f'train={len(train_df)} test={len(test_df)}')


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def train_logistic_regression(train: Input[Dataset], model: Output[Model], c: float):
    import joblib
    import pandas as pd
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    frame = pd.read_csv(train.path)
    clf = make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=1000))
    clf.fit(frame.drop(columns='species'), frame['species'])
    joblib.dump(clf, model.path)
    model.metadata['framework'] = 'scikit-learn'


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def evaluate_model(
    model: Input[Model], test: Input[Dataset], metrics: Output[Metrics]
) -> NamedTuple('Outputs', [('accuracy', float), ('f1_macro', float)]):
    from collections import namedtuple

    import joblib
    import pandas as pd
    from sklearn.metrics import accuracy_score, f1_score

    frame = pd.read_csv(test.path)
    clf = joblib.load(model.path)
    predicted = clf.predict(frame.drop(columns='species'))
    accuracy = float(accuracy_score(frame['species'], predicted))
    f1 = float(f1_score(frame['species'], predicted, average='macro'))
    metrics.log_metric('accuracy', accuracy)
    metrics.log_metric('f1_macro', f1)
    print(f'accuracy={accuracy:.3f} f1_macro={f1:.3f}')
    return namedtuple('Outputs', ['accuracy', 'f1_macro'])(accuracy, f1)


@dsl.pipeline(name='iris-simple', description='Load Iris, split, train logistic regression, evaluate.')
def iris_simple(test_size: float = 0.25, seed: int = 42, c: float = 1.0):
    data = load_iris_data()
    parts = split_data(dataset=data.outputs['dataset'], test_size=test_size, seed=seed)
    trained = train_logistic_regression(train=parts.outputs['train'], c=c)
    evaluate_model(model=trained.outputs['model'], test=parts.outputs['test'])
