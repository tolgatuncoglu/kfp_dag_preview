"""ML training on handwritten digits (scikit-learn's 8x8 MNIST-style dataset, bundled, no download).

ingest -> validate -> stratified split -> fit scaler+PCA on train only -> transform test
-> SVM hyperparameter sweep (ParallelFor, cross-validation) -> pick best -> train final
-> evaluate on held-out test set (accuracy, confusion matrix) -> package + smoke test, or alert
"""
from typing import List, NamedTuple

from kfp import dsl
from kfp.dsl import ClassificationMetrics, Dataset, Input, Metrics, Model, Output

IMAGE = 'python:3.11-slim'
PACKAGES = ['scikit-learn', 'pandas', 'joblib']


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def ingest_digits(raw: Output[Dataset]):
    from sklearn.datasets import load_digits

    frame = load_digits(as_frame=True).frame  # 64 pixel columns (0-16) + 'target'
    frame.to_csv(raw.path, index=False)
    raw.metadata['rows'] = len(frame)
    print(f'{len(frame)} images, {frame.shape[1] - 1} pixels each')


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def validate_data(raw: Input[Dataset]) -> NamedTuple('Outputs', [('passed', bool), ('report', str)]):
    from collections import namedtuple

    import pandas as pd

    frame = pd.read_csv(raw.path)
    pixels, labels = frame.drop(columns='target'), frame['target']
    counts = labels.value_counts()
    problems = []
    if pixels.shape[1] != 64:
        problems.append(f'expected 64 pixels, got {pixels.shape[1]}')
    if frame.isna().any().any():
        problems.append('missing values')
    if pixels.min().min() < 0 or pixels.max().max() > 16:
        problems.append('pixel values outside 0..16')
    if sorted(counts.index) != list(range(10)):
        problems.append(f'labels {sorted(counts.index)} are not 0..9')
    if counts.min() / counts.max() < 0.5:
        problems.append(f'class imbalance {counts.min()}/{counts.max()}')
    report = '; '.join(problems) or f'{len(frame)} rows, classes balanced ({counts.min()}..{counts.max()})'
    print(report)
    return namedtuple('Outputs', ['passed', 'report'])(not problems, report)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def split_data(
    raw: Input[Dataset], train: Output[Dataset], test: Output[Dataset], test_size: float, seed: int
):
    import pandas as pd
    from sklearn.model_selection import train_test_split

    frame = pd.read_csv(raw.path)
    train_df, test_df = train_test_split(
        frame, test_size=test_size, random_state=seed, stratify=frame['target']
    )
    train_df.to_csv(train.path, index=False)
    test_df.to_csv(test.path, index=False)
    print(f'train={len(train_df)} test={len(test_df)}')


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def fit_feature_pipeline(
    train: Input[Dataset],
    n_components: int,
    preprocessor: Output[Model],
    train_features: Output[Dataset],
):
    """Standardize pixels and reduce 64 -> n_components with PCA. Fit on train only to avoid leakage."""
    import joblib
    import pandas as pd
    from sklearn.decomposition import PCA
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    frame = pd.read_csv(train.path)
    prep = make_pipeline(StandardScaler(), PCA(n_components=n_components, random_state=0))
    reduced = prep.fit_transform(frame.drop(columns='target'))
    explained = float(prep.named_steps['pca'].explained_variance_ratio_.sum())
    out = pd.DataFrame(reduced, columns=[f'pc{i}' for i in range(n_components)])
    out['target'] = frame['target'].to_numpy()
    out.to_csv(train_features.path, index=False)
    joblib.dump(prep, preprocessor.path)
    preprocessor.metadata['explained_variance'] = explained
    print(f'PCA keeps {explained:.1%} of variance with {n_components} components')


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def apply_feature_pipeline(
    test: Input[Dataset], preprocessor: Input[Model], test_features: Output[Dataset]
):
    import joblib
    import pandas as pd

    frame = pd.read_csv(test.path)
    prep = joblib.load(preprocessor.path)
    reduced = prep.transform(frame.drop(columns='target'))
    out = pd.DataFrame(reduced, columns=[f'pc{i}' for i in range(reduced.shape[1])])
    out['target'] = frame['target'].to_numpy()
    out.to_csv(test_features.path, index=False)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def tune_svm(train_features: Input[Dataset], params: dict, seed: int) -> str:
    """5-fold CV accuracy for one {'c': ..., 'gamma': ...} grid point. Returns 'C,gamma,score'."""
    import pandas as pd
    from sklearn.model_selection import StratifiedKFold, cross_val_score
    from sklearn.svm import SVC

    c, gamma = float(params['c']), float(params['gamma'])
    frame = pd.read_csv(train_features.path)
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
    scores = cross_val_score(
        SVC(kernel='rbf', C=c, gamma=gamma), frame.drop(columns='target'), frame['target'], cv=cv
    )
    print(f'C={c} gamma={gamma}: {scores.mean():.4f} +/- {scores.std():.4f}')
    return f'{c},{gamma},{scores.mean()}'


@dsl.component(base_image=IMAGE)
def select_best(trials: List[str]) -> NamedTuple(
    'Outputs', [('c', float), ('gamma', float), ('cv_accuracy', float)]
):
    from collections import namedtuple

    parsed = sorted((tuple(map(float, t.split(','))) for t in trials), key=lambda t: -t[2])
    for c, gamma, score in parsed:
        print(f'C={c:<6} gamma={gamma:<6} cv={score:.4f}')
    c, gamma, score = parsed[0]
    return namedtuple('Outputs', ['c', 'gamma', 'cv_accuracy'])(c, gamma, score)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def train_final_model(train_features: Input[Dataset], c: float, gamma: float, model: Output[Model]):
    import joblib
    import pandas as pd
    from sklearn.svm import SVC

    frame = pd.read_csv(train_features.path)
    clf = SVC(kernel='rbf', C=c, gamma=gamma).fit(frame.drop(columns='target'), frame['target'])
    joblib.dump(clf, model.path)
    model.metadata.update({'C': c, 'gamma': gamma, 'support_vectors': int(clf.n_support_.sum())})


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def evaluate_model(
    model: Input[Model],
    test_features: Input[Dataset],
    min_accuracy: float,
    metrics: Output[Metrics],
    confusion: Output[ClassificationMetrics],
) -> NamedTuple('Outputs', [('accuracy', float), ('passed', bool)]):
    from collections import namedtuple

    import joblib
    import pandas as pd
    from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score

    frame = pd.read_csv(test_features.path)
    y_true = frame['target']
    y_pred = joblib.load(model.path).predict(frame.drop(columns='target'))
    accuracy = float(accuracy_score(y_true, y_pred))
    metrics.log_metric('accuracy', accuracy)
    metrics.log_metric('f1_macro', float(f1_score(y_true, y_pred, average='macro')))
    confusion.log_confusion_matrix(
        [str(d) for d in range(10)], confusion_matrix(y_true, y_pred, labels=list(range(10))).tolist()
    )
    print(classification_report(y_true, y_pred))
    return namedtuple('Outputs', ['accuracy', 'passed'])(accuracy, accuracy >= min_accuracy)


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def package_model(preprocessor: Input[Model], model: Input[Model], bundle: Output[Model]):
    """Join preprocessing and classifier into one sklearn Pipeline that accepts raw pixels."""
    import joblib
    from sklearn.pipeline import Pipeline

    prep = joblib.load(preprocessor.path)
    serving = Pipeline([*prep.steps, ('svm', joblib.load(model.path))])
    joblib.dump(serving, bundle.path)
    bundle.metadata['input'] = '64 raw pixel values, 0..16'


@dsl.component(base_image=IMAGE, packages_to_install=PACKAGES)
def smoke_test(bundle: Input[Model], raw: Input[Dataset], samples: int):
    import joblib
    import pandas as pd

    frame = pd.read_csv(raw.path).sample(samples, random_state=1)
    predicted = joblib.load(bundle.path).predict(frame.drop(columns='target'))
    hits = int((predicted == frame['target'].to_numpy()).sum())
    print(f'serving bundle predicted {hits}/{samples} raw samples correctly')
    if hits < samples * 0.9:
        raise RuntimeError('smoke test failed')


@dsl.component(base_image=IMAGE)
def alert(message: str):
    print(f'ALERT: {message}')


@dsl.pipeline(name='digits-svm-training', description='Train, tune and evaluate an SVM digit classifier.')
def digits_svm_training(
    test_size: float = 0.2, n_components: int = 30, min_accuracy: float = 0.95, seed: int = 42
):
    raw = ingest_digits()
    check = validate_data(raw=raw.outputs['raw'])

    with dsl.If(check.outputs['passed'] == True):  # noqa: E712
        parts = split_data(raw=raw.outputs['raw'], test_size=test_size, seed=seed)
        prep = fit_feature_pipeline(train=parts.outputs['train'], n_components=n_components)
        test_feats = apply_feature_pipeline(
            test=parts.outputs['test'], preprocessor=prep.outputs['preprocessor']
        )

        grid = [{'c': c, 'gamma': g} for c in (1.0, 10.0) for g in (0.001, 0.01, 0.05)]
        with dsl.ParallelFor(grid, parallelism=3) as params:
            trial = tune_svm(
                train_features=prep.outputs['train_features'], params=params, seed=seed
            )
        best = select_best(trials=dsl.Collected(trial.output))

        final = train_final_model(
            train_features=prep.outputs['train_features'],
            c=best.outputs['c'],
            gamma=best.outputs['gamma'],
        )
        ev = evaluate_model(
            model=final.outputs['model'],
            test_features=test_feats.outputs['test_features'],
            min_accuracy=min_accuracy,
        )

        with dsl.If(ev.outputs['passed'] == True):  # noqa: E712
            bundle = package_model(
                preprocessor=prep.outputs['preprocessor'], model=final.outputs['model']
            )
            smoke_test(bundle=bundle.outputs['bundle'], raw=raw.outputs['raw'], samples=50)
        with dsl.Else():
            alert(message='test accuracy below threshold, model not packaged')
    with dsl.Else():
        alert(message=check.outputs['report'])
