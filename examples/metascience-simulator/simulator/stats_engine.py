"""Pure-Python exact statistical primitives (OLS, t-tests, p-values, BH-FDR).

Zero third-party numeric dependencies so sandboxed Analyst agents can execute
real, deterministic regressions on any Python 3.9+ environment and emit
byte-reproducible SHA-256 derivatives.
"""
from __future__ import annotations

import math
from typing import Dict, List, Sequence, Tuple


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs)


def _std(xs: Sequence[float], ddof: int = 1) -> float:
    m = _mean(xs)
    var = sum((x - m) ** 2 for x in xs) / max(len(xs) - ddof, 1)
    return math.sqrt(var)


def standardize(xs: Sequence[float]) -> List[float]:
    m = _mean(xs)
    s = _std(xs, ddof=1)
    if s == 0.0:
        return [0.0 for _ in xs]
    return [(x - m) / s for x in xs]


def _mat_transpose(A: List[List[float]]) -> List[List[float]]:
    return [list(col) for col in zip(*A)]


def _mat_mul(A: List[List[float]], B: List[List[float]]) -> List[List[float]]:
    bt = _mat_transpose(B)
    return [[sum(a * b for a, b in zip(row, col)) for col in bt] for row in A]


def _mat_vec(A: List[List[float]], v: List[float]) -> List[float]:
    return [sum(a * b for a, b in zip(row, v)) for row in A]


def _invert_matrix(M: List[List[float]]) -> List[List[float]]:
    """Gauss-Jordan elimination with partial pivoting for small design matrices."""
    n = len(M)
    aug = [row[:] + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(M)]
    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(aug[r][col]))
        pivot = aug[pivot_row][col]
        if abs(pivot) < 1e-12:
            raise ValueError("Singular design matrix in OLS regression")
        aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        inv_p = 1.0 / aug[col][col]
        aug[col] = [x * inv_p for x in aug[col]]
        for r in range(n):
            if r != col:
                factor = aug[r][col]
                if factor != 0.0:
                    aug[r] = [a - factor * b for a, b in zip(aug[r], aug[col])]
    return [row[n:] for row in aug]


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for regularized incomplete beta function (Lentz)."""
    max_iter = 200
    eps = 3e-12
    fpmin = 1e-30
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def student_t_two_sided_p(t_stat: float, df: int) -> float:
    """Exact two-sided p-value for Student's t distribution."""
    if df <= 0:
        return 1.0
    x = df / (df + t_stat * t_stat)
    p = _betainc(0.5 * df, 0.5, x)
    return max(min(p, 1.0), 1e-300)


def fit_ols(
    rows: Sequence[Dict[str, float]],
    outcome: str,
    predictor: str,
    covariates: Sequence[str] = (),
    z_score: bool = True,
) -> Dict[str, object]:
    """Fit OLS: outcome ~ 1 + predictor + covariates on complete cases.

    Returns standardized beta, SE, t, two-sided p, R^2, N, and covariate estimates.
    """
    cols = [outcome, predictor, *covariates]
    complete = [r for r in rows if all(c in r and r[c] is not None for c in cols)]
    n = len(complete)
    p_cols = 2 + len(covariates)
    if n <= p_cols + 1:
        raise ValueError(f"Insufficient complete cases (n={n}) for {cols}")

    series: Dict[str, List[float]] = {}
    for c in cols:
        vals = [float(r[c]) for r in complete]
        series[c] = standardize(vals) if z_score else vals

    y = series[outcome]
    pred_names = ["intercept", predictor, *covariates]
    X = [[1.0] + [series[c][i] for c in [predictor, *covariates]] for i in range(n)]
    Xt = _mat_transpose(X)
    XtX = _mat_mul(Xt, X)
    XtX_inv = _invert_matrix(XtX)
    Xty = _mat_vec(Xt, y)
    beta = _mat_vec(XtX_inv, Xty)

    y_hat = _mat_vec(X, beta)
    residuals = [yi - yhi for yi, yhi in zip(y, y_hat)]
    df = n - p_cols
    rss = sum(e * e for e in residuals)
    y_mean = _mean(y)
    tss = sum((yi - y_mean) ** 2 for yi in y)
    r2 = 1.0 - (rss / tss) if tss > 0 else 0.0
    sigma2 = rss / df

    ses = [math.sqrt(max(sigma2 * XtX_inv[j][j], 1e-18)) for j in range(p_cols)]
    t_stats = [b / se for b, se in zip(beta, ses)]
    p_vals = [student_t_two_sided_p(t, df) for t in t_stats]

    return {
        "outcome": outcome,
        "predictor": predictor,
        "covariates": list(covariates),
        "n": n,
        "df": df,
        "beta": round(beta[1], 6),
        "se": round(ses[1], 6),
        "t": round(t_stats[1], 6),
        "p": float(f"{p_vals[1]:.6g}"),
        "r2": round(r2, 6),
        "all_terms": {
            name: {
                "beta": round(beta[j], 6),
                "se": round(ses[j], 6),
                "t": round(t_stats[j], 6),
                "p": float(f"{p_vals[j]:.6g}"),
            }
            for j, name in enumerate(pred_names)
        },
    }


def bh_fdr(p_values: Sequence[float]) -> List[float]:
    """Benjamini-Hochberg FDR q-values preserving original order."""
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda pair: pair[1])
    q_sorted = [0.0] * m
    running_min = 1.0
    for rank_idx in range(m - 1, -1, -1):
        orig_idx, p = indexed[rank_idx]
        rank = rank_idx + 1
        q = min(running_min, (p * m) / rank)
        running_min = q
        q_sorted[orig_idx] = float(f"{min(max(q, 0.0), 1.0):.6g}")
    return q_sorted
