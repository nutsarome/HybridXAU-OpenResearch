"""Standalone Quantitative Research & Risk Toolkit (inspired by Aurum v2 / zero-was-here/tradingbot).

Three production-grade layers designed to drop directly into Futures / Order Flow (CME GC, MGC,
NQ, MNQ, ES, MES) or multi-asset research pipelines with zero project-specific coupling:

1. Point-in-Time (PIT) Alignment & Future-Perturbation Leakage Audit
   - ``asof_join``: strict ``available_at <= decision_time`` causal alignment (never back-fills).
   - ``audit_point_in_time``: perturbs and truncates future OHLCV/order-flow bars after cutoffs
     and verifies bit-identical prefix outputs (catching shift(-1), full-sample z-scores,
     centered windows, bfill, and developing-session Volume Profile leaks).

2. Deflated Sharpe Ratio (DSR), PSR & Minimum Track Record Length (MinTRL)
   - Mertens (2002) / Opdyke (2007) non-normal Sharpe standard error (skew + Pearson kurtosis).
   - Bailey & Lopez de Prado (2012, 2014) PSR, E[max SR], DSR, and MinTRL.
   - Guardrail warning if excess kurtosis is mistakenly passed instead of Pearson kurtosis.

3. Volatility Targeting + Drawdown De-Risking + Rebalance Deadband
   - ``InstrumentSpec`` for CME Futures (GC/MGC/NQ/MNQ/ES/MES) & CFDs (rounding toward zero).
   - ``VolTargetSizer`` with inverse-vol scaling, half-Kelly vol cap, stepwise drawdown throttle,
     and turnover-reducing rebalance deadband (Carver / Moreira & Muir 2017).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
import math
import warnings

import numpy as np
import pandas as pd
from scipy import stats as sps

EULER_MASCHERONI = 0.5772156649015329
DEFAULT_DRAWDOWN_DERISK: tuple[tuple[float, float], ...] = ((0.05, 0.50), (0.08, 0.25))


# ======================================================================================
# 1. POINT-IN-TIME (PIT) ALIGNMENT & LEAKAGE AUDIT
# ======================================================================================
def asof_join(
    decision_times: pd.Series | pd.DatetimeIndex,
    right: pd.DataFrame,
    *,
    columns: list[str] | None = None,
    available_col: str = "available_at",
    tolerance: pd.Timedelta | None = None,
    index: pd.Index | None = None,
) -> pd.DataFrame:
    """Strictly causal join: at each decision time T, take latest ``right`` row with available_at <= T.

    Critical for Futures / Order Flow when joining Prior Day Value Area (VAH/VAL/POC), Overnight
    High/Low, Higher-TF bars, or macro releases onto intraday execution bars.
    """
    if available_col not in right.columns:
        raise KeyError(f"right frame lacks {available_col!r}")
    if isinstance(decision_times, pd.Series):
        out_index = index if index is not None else decision_times.index
        times = pd.DatetimeIndex(decision_times)
    else:
        times = pd.DatetimeIndex(decision_times)
        out_index = index if index is not None else times
    if times.tz is None:
        if len(times):
            raise ValueError("decision_times must be tz-aware UTC")
        times = times.tz_localize("UTC")

    cols = [c for c in (columns or list(right.columns)) if c != available_col]
    missing = [c for c in cols if c not in right.columns]
    if missing:
        raise KeyError(f"right frame lacks columns {missing}")

    r = right[[available_col] + cols].copy()
    avail = pd.DatetimeIndex(r[available_col])
    if avail.tz is None and len(avail.dropna()):
        raise ValueError(f"right[{available_col!r}] must be tz-aware UTC")
    r[available_col] = avail.tz_localize("UTC") if avail.tz is None else avail.tz_convert("UTC")
    r = r.dropna(subset=[available_col]).sort_values(available_col, kind="stable")
    r = r.drop_duplicates(subset=[available_col], keep="last").rename(columns={available_col: "_avail"})
    r["_avail"] = r["_avail"].astype("datetime64[ns, UTC]")

    left = pd.DataFrame({"_t": times.tz_convert("UTC").astype("datetime64[ns, UTC]")})
    left["_pos"] = range(len(left))
    valid = left["_t"].notna().to_numpy()
    left_sorted = left.loc[valid].sort_values("_t", kind="stable")
    if len(r) == 0 or len(left_sorted) == 0:
        result = pd.DataFrame({c: right[c].iloc[:0].reindex(range(len(left))) for c in cols})
        result.index = out_index
        return result

    merged = pd.merge_asof(
        left_sorted,
        r,
        left_on="_t",
        right_on="_avail",
        direction="backward",
        allow_exact_matches=True,
        tolerance=tolerance,
    )
    merged = merged.set_index("_pos").reindex(range(len(left)))
    result = merged[cols].reset_index(drop=True)
    result.index = out_index
    return result


def _perturb_after(df: pd.DataFrame, cutoff: int, seed: int) -> pd.DataFrame:
    """Keep rows <= cutoff identical; replace every numeric bar/order-flow column > cutoff."""
    rng = np.random.default_rng(seed)
    out = df.copy()
    k = len(out) - (cutoff + 1)
    if k <= 0:
        return out

    # Perturb OHLC coherently if present so OHLC invariants stay valid
    ohlc = {"open", "high", "low", "close"}
    if ohlc.issubset(out.columns):
        base = float(out["close"].iloc[cutoff]) * 1.37
        rets = rng.normal(0.0, 0.025, size=k)
        c = base * np.exp(np.cumsum(rets))
        o = np.concatenate(([base], c[:-1]))
        w = np.abs(rng.normal(0.0, 0.012, size=k)) * np.maximum(o, c)
        h = np.maximum(o, c) + w
        lo = np.maximum(1e-6, np.minimum(o, c) - w)
        sl = out.index[cutoff + 1 :]
        out.loc[sl, "open"] = o
        out.loc[sl, "high"] = h
        out.loc[sl, "low"] = lo
        out.loc[sl, "close"] = c

    sl = out.index[cutoff + 1 :]
    for col in out.columns:
        if col in ohlc:
            continue
        if pd.api.types.is_numeric_dtype(out[col]):
            scale = float(np.nanstd(out[col].iloc[: cutoff + 1].to_numpy(dtype=float)))
            if not math.isfinite(scale) or scale <= 0:
                scale = 1.0
            noise = rng.normal(0.0, scale * 3.0, size=k)
            if (out[col].iloc[: cutoff + 1].dropna() >= 0).all():
                noise = np.abs(noise) + scale * 0.5
            out.loc[sl, col] = noise
    return out


def _as_frame(obj: pd.DataFrame | pd.Series) -> pd.DataFrame:
    if isinstance(obj, pd.Series):
        return obj.to_frame(name=obj.name or "signal")
    return obj


@dataclass
class LeakageAuditResult:
    passed: bool
    cutoffs_checked: list[int]
    problems: list[str] = field(default_factory=list)
    non_vacuous: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


def audit_point_in_time(
    compute_fn: Callable[[pd.DataFrame], pd.DataFrame | pd.Series],
    df: pd.DataFrame,
    *,
    cutoffs: Sequence[int] | None = None,
    check_non_vacuous: bool = True,
    seed: int = 42,
) -> LeakageAuditResult:
    """Verify that ``compute_fn(df)`` is strictly point-in-time (zero lookahead bias).

    For each cutoff ``t``, computes features on:
      1. ``full``      : original dataframe
      2. ``perturbed`` : identical up to ``t``, unrelated random future after ``t``
      3. ``truncated`` : sliced ``df.iloc[:t+1]``

    All rows ``<= t`` must match bit-for-bit (NaN == NaN). Any mismatch flags lookahead leakage.
    """
    n = len(df)
    if cutoffs is None:
        cutoffs = [int(n * q) for q in (0.35, 0.65, 0.85) if 10 <= int(n * q) < n - 5]
    cuts = [int(t) for t in cutoffs if 0 <= int(t) < n - 1]
    if not cuts:
        raise ValueError("Need at least one valid cutoff strictly inside dataframe length")

    full = _as_frame(compute_fn(df))
    problems: list[str] = []
    reacted = False

    for i, t in enumerate(cuts):
        pert_df = _perturb_after(df, t, seed=seed + i)
        trunc_df = df.iloc[: t + 1].copy()

        for label, alt_df in (("perturbed", pert_df), ("truncated", trunc_df)):
            other = _as_frame(compute_fn(alt_df))
            if list(full.columns) != list(other.columns):
                problems.append(f"t={t}/{label}: column mismatch {list(full.columns)} vs {list(other.columns)}")
                continue
            x = full.iloc[: t + 1].to_numpy(dtype=float)
            y = other.iloc[: t + 1].to_numpy(dtype=float)
            same = (x == y) | (np.isnan(x) & np.isnan(y))
            for j in np.flatnonzero(~same.all(axis=0)):
                row = int(np.flatnonzero(~same[:, j])[0])
                problems.append(
                    f"t={t}/{label}: col {full.columns[j]!r} leaked at row {row} "
                    f"(full={x[row, j]!r} vs {label}={y[row, j]!r})"
                )
            if label == "perturbed" and t == min(cuts):
                fx = full.iloc[t + 1 :].to_numpy(dtype=float)
                fy = other.iloc[t + 1 :].to_numpy(dtype=float)
                if (~((fx == fy) | (np.isnan(fx) & np.isnan(fy)))).any():
                    reacted = True

    non_vacuous = True
    if check_non_vacuous:
        t_last = max(cuts)
        populated = full.iloc[: t_last + 1].notna().any()
        if not populated.all():
            non_vacuous = False
            problems.append(f"vacuous: columns never populated by t={t_last}: {list(populated[~populated].index)}")
        if not reacted:
            non_vacuous = False
            problems.append("vacuous: perturbing future bars produced zero change after cutoff")

    return LeakageAuditResult(
        passed=len(problems) == 0,
        cutoffs_checked=cuts,
        problems=problems,
        non_vacuous=non_vacuous,
    )


# ======================================================================================
# 2. DEFLATED SHARPE RATIO (DSR), PSR & MINIMUM TRACK RECORD LENGTH (MinTRL)
# ======================================================================================
def _clean(values: np.ndarray | pd.Series | Sequence[float]) -> np.ndarray:
    x = np.asarray(values, dtype=float).ravel()
    return x[np.isfinite(x)]


def return_moments(returns: np.ndarray | pd.Series | Sequence[float]) -> tuple[float, float]:
    """Return (skewness, Pearson kurtosis) using biased sample moments (normal -> (0, 3))."""
    x = _clean(returns)
    if x.size < 3 or float(x.std()) == 0.0:
        return 0.0, 3.0
    return float(sps.skew(x, bias=True)), float(sps.kurtosis(x, fisher=False, bias=True))


def _sr_var_term(sr: float, skew: float, kurt: float) -> float:
    if np.isfinite(skew) and np.isfinite(kurt) and kurt < (1.0 + skew * skew) * (1.0 - 1e-9):
        warnings.warn(
            f"kurt={kurt:.4g} < 1 + skew^2 = {1.0 + skew * skew:.4g}; expected PEARSON kurtosis "
            "(normal = 3), not excess kurtosis (normal = 0).",
            RuntimeWarning,
            stacklevel=3,
        )
    v = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    return max(v, 1e-12)


def probabilistic_sharpe(
    sr: float, n: int, skew: float = 0.0, kurt: float = 3.0, sr_star: float = 0.0
) -> float:
    """Probabilistic Sharpe Ratio P[true SR > sr_star] (Bailey & Lopez de Prado 2012)."""
    if not (math.isfinite(sr) and math.isfinite(sr_star)) or n < 2:
        return float("nan")
    z = (sr - sr_star) * math.sqrt(n - 1) / math.sqrt(_sr_var_term(sr, skew, kurt))
    return float(sps.norm.cdf(z))


def expected_max_sharpe(n_trials: int, var: float, mean: float = 0.0) -> float:
    """Expected maximum of ``n_trials`` iid N(mean, var) Sharpe estimates (Bailey & LdP 2014)."""
    if var < 0:
        raise ValueError("var must be non-negative")
    n = float(n_trials)
    if n <= 1:
        return float(mean)
    g = EULER_MASCHERONI
    z = (1.0 - g) * sps.norm.ppf(1.0 - 1.0 / n) + g * sps.norm.ppf(1.0 - 1.0 / (n * math.e))
    return float(mean + math.sqrt(var) * z)


def deflated_sharpe(
    sr: float,
    n: int,
    skew: float = 0.0,
    kurt: float = 3.0,
    trial_srs: np.ndarray | pd.Series | Sequence[float] | None = None,
    *,
    n_trials: int | None = None,
    trial_var: float | None = None,
) -> float:
    """Deflated Sharpe Ratio = PSR(E[max SR]) correcting for selection bias & non-normality."""
    if trial_srs is not None:
        t = _clean(trial_srs)
        n_eff = int(n_trials) if n_trials is not None else int(t.size)
        var = float(t.var(ddof=1)) if t.size > 1 else 0.0
        if trial_var is not None:
            var = float(trial_var)
    else:
        n_eff = int(n_trials) if n_trials is not None else 1
        var = float(trial_var) if trial_var is not None else (1.0 / (n - 1) if n > 1 else 0.0)
    sr0 = expected_max_sharpe(n_eff, var) if n_eff > 1 else 0.0
    return probabilistic_sharpe(sr, n, skew, kurt, sr_star=sr0)


def min_track_record_length(
    sr: float, skew: float = 0.0, kurt: float = 3.0, sr_star: float = 0.0, prob: float = 0.95
) -> float:
    """Minimum number of observations needed for PSR(sr_star) >= prob (Bailey & LdP 2012)."""
    if not 0.0 < prob < 1.0:
        raise ValueError("prob must be in (0, 1)")
    if not math.isfinite(sr) or sr <= sr_star:
        return float("inf")
    z = float(sps.norm.ppf(prob))
    return float(1.0 + _sr_var_term(sr, skew, kurt) * (z / (sr - sr_star)) ** 2)


def sharpe_audit(
    returns: np.ndarray | pd.Series | Sequence[float],
    *,
    n_trials: int = 1,
    periods: float = 252.0,
    trial_srs: np.ndarray | pd.Series | Sequence[float] | None = None,
    trial_var: float | None = None,
    dsr_bar: float = 0.95,
) -> dict:
    """One-call statistical gate for a return series (daily, monthly, or per-trade)."""
    x = _clean(returns)
    n = int(x.size)
    if n < 2 or float(x.std(ddof=1)) <= 0.0:
        return dict(n_obs=n, sr_per_period=float("nan"), sr_ann=float("nan"), psr=float("nan"),
                    dsr=float("nan"), passed_dsr=False)
    sr_p = float(x.mean() / x.std(ddof=1))
    sr_ann = sr_p * math.sqrt(periods)
    sk, kt = return_moments(x)
    psr = probabilistic_sharpe(sr_p, n, sk, kt, sr_star=0.0)
    dsr = deflated_sharpe(sr_p, n, sk, kt, trial_srs=trial_srs, n_trials=n_trials, trial_var=trial_var)
    min_trl = min_track_record_length(sr_p, sk, kt, sr_star=0.0, prob=dsr_bar)
    return dict(
        n_obs=n,
        periods_per_year=periods,
        n_trials=int(n_trials),
        sr_per_period=round(sr_p, 5),
        sr_ann=round(sr_ann, 3),
        skew=round(sk, 3),
        pearson_kurt=round(kt, 3),
        psr=round(psr, 4),
        dsr=round(dsr, 4),
        min_trl_obs=round(min_trl, 1) if math.isfinite(min_trl) else float("inf"),
        min_trl_years=round(min_trl / periods, 2) if math.isfinite(min_trl) else float("inf"),
        passed_dsr=bool(math.isfinite(dsr) and dsr >= dsr_bar),
    )


# ======================================================================================
# 3. VOLATILITY TARGETING + DRAWDOWN DE-RISKING + REBALANCE DEADBAND
# ======================================================================================
@dataclass(frozen=True)
class InstrumentSpec:
    """Contract specification for Futures (CME GC/MGC/NQ/MNQ/ES/MES) or CFDs (XAUUSD/BTCUSD).

    ``point_value`` is USD per 1.0 price unit per 1 contract/lot:
      - CME GC  (Gold Futures):  100.0 USD / oz,   lot_step = 1.0, min_lot = 1.0
      - CME MGC (Micro Gold):     10.0 USD / oz,   lot_step = 1.0, min_lot = 1.0
      - CME NQ  (Nasdaq 100):     20.0 USD / pt,   lot_step = 1.0, min_lot = 1.0
      - CME MNQ (Micro Nasdaq):    2.0 USD / pt,   lot_step = 1.0, min_lot = 1.0
      - CME ES  (S&P 500):        50.0 USD / pt,   lot_step = 1.0, min_lot = 1.0
      - CME MES (Micro S&P 500):   5.0 USD / pt,   lot_step = 1.0, min_lot = 1.0
      - MT5 XAUUSD (Spot CFD):   100.0 USD / oz,   lot_step = 0.01, min_lot = 0.01
    """

    symbol: str
    point_value: float
    min_lot: float = 1.0
    lot_step: float = 1.0
    max_lot: float = 100.0

    def round_toward_zero(self, qty: float) -> float:
        """Round signed contracts/lots TOWARD zero onto the grid — rounding never adds risk."""
        if not math.isfinite(qty) or qty == 0.0:
            return 0.0
        steps = math.floor(abs(qty) / self.lot_step + 1e-12)
        mag = round(steps * self.lot_step, 8)
        if mag < self.min_lot - 1e-12:
            return 0.0
        mag = min(mag, self.max_lot)
        return math.copysign(mag, qty)


CME_PRESETS: dict[str, InstrumentSpec] = {
    "GC": InstrumentSpec("GC", point_value=100.0, min_lot=1.0, lot_step=1.0, max_lot=50.0),
    "MGC": InstrumentSpec("MGC", point_value=10.0, min_lot=1.0, lot_step=1.0, max_lot=50.0),
    "NQ": InstrumentSpec("NQ", point_value=20.0, min_lot=1.0, lot_step=1.0, max_lot=50.0),
    "MNQ": InstrumentSpec("MNQ", point_value=2.0, min_lot=1.0, lot_step=1.0, max_lot=50.0),
    "ES": InstrumentSpec("ES", point_value=50.0, min_lot=1.0, lot_step=1.0, max_lot=50.0),
    "MES": InstrumentSpec("MES", point_value=5.0, min_lot=1.0, lot_step=1.0, max_lot=50.0),
    "XAUUSD": InstrumentSpec("XAUUSD", point_value=100.0, min_lot=0.01, lot_step=0.01, max_lot=10.0),
}


def drawdown_multiplier(drawdown: float, steps: Sequence[tuple[float, float]]) -> float:
    """Cumulative exposure throttle: smallest multiplier whose drawdown threshold is reached."""
    dd = abs(float(drawdown)) if math.isfinite(drawdown) else 0.0
    mult = 1.0
    for thr, m in sorted(steps):
        if dd >= thr - 1e-12:
            mult = min(mult, float(m))
    return mult


def _apply_deadband(target: float, current: float, band: float, hard_cap: float) -> tuple[float, bool]:
    """Skip tiny rebalances inside deadband; NEVER suppress reversals, exits to 0, or cap breaches."""
    if band <= 0.0 or current == 0.0 or target == 0.0:
        return target, False
    if (target > 0) != (current > 0):
        return target, False
    if abs(current) > hard_cap + 1e-12:
        return target, False
    if abs(target - current) < band * max(abs(target), abs(current)):
        return current, True
    return target, False


@dataclass
class SizingBreakdown:
    forecast: float
    vol_ann: float
    equity: float
    price: float
    raw_notional: float = 0.0
    capped_notional: float = 0.0
    drawdown: float = 0.0
    drawdown_mult: float = 1.0
    raw_qty: float = 0.0
    rounded_qty: float = 0.0
    final_qty: float = 0.0
    kept_current: bool = False
    caps_hit: list[str] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class VolTargetSizer:
    """Volatility-targeting position sizer for Futures contracts or CFD lots.

    ``notional = forecast * (target_vol / max(vol_ann, min_vol)) * equity``
    bounded by ``max_leverage``, optional half-Kelly ``kelly_cap``, stepwise ``drawdown_derisk``,
    instrument contract grid (rounded toward zero), and turnover ``rebalance_band``.
    """

    def __init__(
        self,
        target_vol: float = 0.12,
        max_leverage: float = 3.0,
        max_qty: float | None = None,
        rebalance_band: float = 0.15,
        kelly_cap: float | None = 0.30,
        drawdown_derisk: Sequence[tuple[float, float]] | None = DEFAULT_DRAWDOWN_DERISK,
        *,
        min_vol: float = 0.04,
    ) -> None:
        if target_vol <= 0 or max_leverage <= 0 or min_vol <= 0:
            raise ValueError("target_vol, max_leverage, and min_vol must be positive")
        if not 0.0 <= rebalance_band < 1.0:
            raise ValueError("rebalance_band must be in [0, 1)")
        if kelly_cap is not None and kelly_cap <= 0:
            raise ValueError("kelly_cap must be positive or None")
        self.target_vol = float(target_vol)
        self.max_leverage = float(max_leverage)
        self.max_qty = None if max_qty is None else float(max_qty)
        self.rebalance_band = float(rebalance_band)
        self.kelly_cap = None if kelly_cap is None else float(kelly_cap)
        self.drawdown_derisk = tuple(sorted((float(a), float(b)) for a, b in (drawdown_derisk or ())))
        self.min_vol = float(min_vol)

    def breakdown(
        self,
        forecast: float,
        vol_ann: float,
        equity: float,
        price: float,
        instrument: InstrumentSpec,
        *,
        current_qty: float = 0.0,
        drawdown: float = 0.0,
    ) -> SizingBreakdown:
        bd = SizingBreakdown(float(forecast), float(vol_ann), float(equity), float(price), drawdown=float(drawdown))
        f = float(forecast)
        if not math.isfinite(f) or f == 0.0:
            bd.note = "zero/non-finite forecast -> flat"
            return bd
        f = max(-1.0, min(1.0, f))
        if not (math.isfinite(equity) and equity > 0 and math.isfinite(price) and price > 0):
            bd.note = "invalid equity or price -> flat"
            return bd
        if not (math.isfinite(vol_ann) and vol_ann > 0):
            bd.note = "invalid volatility -> flat"
            return bd

        vol = max(float(vol_ann), self.min_vol)
        if vol > vol_ann:
            bd.caps_hit.append(f"min_vol={self.min_vol:.2f}")

        notional = f * (self.target_vol / vol) * equity
        bd.raw_notional = notional

        cap_notional = self.max_leverage * equity
        cap_name = f"max_leverage={self.max_leverage:.2f}"
        if self.kelly_cap is not None:
            k_notional = self.kelly_cap * equity / vol
            if k_notional < cap_notional:
                cap_notional = k_notional
                cap_name = f"kelly_cap={self.kelly_cap:.2f}"
        if abs(notional) > cap_notional:
            bd.caps_hit.append(cap_name)
            notional = math.copysign(cap_notional, notional)
        bd.capped_notional = notional

        mult = drawdown_multiplier(drawdown, self.drawdown_derisk)
        bd.drawdown_mult = mult
        notional *= mult

        unit_notional = instrument.point_value * price
        qty = notional / unit_notional
        hard_cap = instrument.max_lot if self.max_qty is None else min(self.max_qty, instrument.max_lot)
        lev_cap_qty = (cap_notional * mult) / unit_notional
        eff_cap = min(hard_cap, lev_cap_qty)
        if abs(qty) > hard_cap:
            bd.caps_hit.append(f"max_qty={hard_cap:g}")
            qty = math.copysign(hard_cap, qty)
        bd.raw_qty = qty
        rounded = instrument.round_toward_zero(qty)
        bd.rounded_qty = rounded

        final, kept = _apply_deadband(rounded, float(current_qty), self.rebalance_band, eff_cap)
        if kept:
            final = instrument.round_toward_zero(final)
        bd.kept_current = kept
        bd.final_qty = final
        return bd

    def target_qty(
        self,
        forecast: float,
        vol_ann: float,
        equity: float,
        price: float,
        instrument: InstrumentSpec,
        *,
        current_qty: float = 0.0,
        drawdown: float = 0.0,
    ) -> float:
        return self.breakdown(
            forecast, vol_ann, equity, price, instrument, current_qty=current_qty, drawdown=drawdown
        ).final_qty
