"""Phase 9: Causal CPCV meta-labeling, adaptive NO-TRADE selector, and spread persistence."""

from itertools import combinations
import lightgbm as lgb
import numpy as np
import pandas as pd
from src.base import utc
from src.research.phase6_signal import forecast
from src.research.phase6_sim import BAR, CAP
from src.research.phase7_model import PARAMS, ROUNDS, setup
from src.research.phase8_model import (
    BOOKS,
    LIQ,
    NET,
    SHRINK,
    OBJECTIVES,
    design as base_design,
    find_quote,
    training,
)
from src.research.phase9_calendar import holiday_mask
from src.research.simulation import COSTS

ARMS = ("fixed_4book", "adaptive_meta", "vol_expansion")
CPCV_GROUPS = 6
CPCV_TEST_GROUPS = 2
META_LIQ = [*LIQ, "spread_stable"]
META_NET = [*NET, "spread_stable", "vol_compress"]
META_MARGIN = 0.02
EMBARGO = pd.Timedelta(hours=4)


def design(raw, spreads):
    d, names = base_design(raw, spreads)
    spread_closed = spreads.shift(freq="15min").reindex(d.index)
    # Causal 8-bar (2-hour) rolling fraction of bars with mean spread <= CAP
    d["spread_stable"] = (
        (spread_closed <= CAP + 1e-9).rolling(8, min_periods=1).mean().astype(float)
    )
    d["vol_compress"] = (d["M15_atr_ratio"] < 0.90).astype(float)
    d["cme_open"] = holiday_mask(d.index)
    # Pre-screened structural breakout trigger (passed 2021-2025 split-half + both-sides screen)
    d["vol_break_ok"] = (
        (d["state"] < 2)
        & (d["M15_atr_ratio"] < 0.90)
        & (d["breakout"] == d["direction"])
        & (d["efficiency"] > 0.35)
    )
    if not np.isfinite(d[META_NET].to_numpy()).all():
        raise ValueError("Invalid Phase 9 predictor")
    return d, names


def cpcv_splits(index: pd.DatetimeIndex, known_at: pd.Series, n_groups=CPCV_GROUPS, k_test=CPCV_TEST_GROUPS):
    """Combinatorial Purged Cross-Validation splits with strict 4-hour embargo."""
    n = len(index)
    if n < n_groups * 10:
        raise ValueError("Insufficient observations for CPCV")
    bounds = np.linspace(0, n, n_groups + 1, dtype=int)
    groups = [np.arange(bounds[i], bounds[i + 1]) for i in range(n_groups)]
    splits = []
    for test_ids in combinations(range(n_groups), k_test):
        test_idx = np.concatenate([groups[g] for g in test_ids])
        test_start = index[test_idx[0]]
        test_end = known_at.iloc[test_idx].max()
        # Purge any training sample whose label horizon overlaps ANY test block + embargo
        keep = np.ones(n, dtype=bool)
        for g in test_ids:
            g_idx = groups[g]
            t_lo = index[g_idx[0]] - EMBARGO
            t_hi = known_at.iloc[g_idx].max() + EMBARGO
            overlap = (index <= t_hi) & (known_at >= t_lo)
            keep &= ~overlap.to_numpy()
        keep[test_idx] = False
        train_idx = np.flatnonzero(keep)
        if len(train_idx) >= 60 and len(test_idx) >= 15:
            splits.append((train_idx, test_idx, test_ids, test_start, test_end))
    return splits


def cpcv_evaluate(d, net_t):
    """Estimate out-of-fold purged expectancy per book and PBO strictly inside the training fold."""
    x_all = d.loc[net_t.index, META_NET]
    y_edge = net_t["net_r"].to_numpy(dtype=float)
    y_win = (y_edge > 0).astype(int)
    books_arr = d.loc[net_t.index, "book"].to_numpy()
    splits = cpcv_splits(net_t.index, net_t["known_at"])
    oof_edge = np.zeros(len(net_t), dtype=float)
    oof_win = np.zeros(len(net_t), dtype=float)
    oof_cnt = np.zeros(len(net_t), dtype=int)
    split_oos_means = []
    split_is_means = []
    for tr, te, *_ in splits:
        if len(np.unique(y_win[tr])) < 2:
            continue
        m_e = lgb.train(
            dict(PARAMS, objective="regression"),
            lgb.Dataset(x_all.iloc[tr], label=y_edge[tr]),
            num_boost_round=ROUNDS,
        )
        m_w = lgb.train(
            dict(PARAMS, objective="binary"),
            lgb.Dataset(x_all.iloc[tr], label=y_win[tr]),
            num_boost_round=ROUNDS,
        )
        pe = m_e.predict(x_all.iloc[te], num_threads=2)
        pw = m_w.predict(x_all.iloc[te], num_threads=2)
        oof_edge[te] += pe
        oof_win[te] += pw
        oof_cnt[te] += 1
        # Track realized net_r of top-predicted subset (IS vs OOS) for PBO proxy
        pe_tr = m_e.predict(x_all.iloc[tr], num_threads=2)
        sel_tr = pe_tr >= 0.05
        sel_te = pe >= 0.05
        if sel_tr.sum() >= 5 and sel_te.sum() >= 5:
            split_is_means.append(float(y_edge[tr][sel_tr].mean()))
            split_oos_means.append(float(y_edge[te][sel_te].mean()))

    valid = oof_cnt > 0
    oof_edge[valid] /= oof_cnt[valid]
    oof_win[valid] /= oof_cnt[valid]
    book_policy = {}
    for book in BOOKS:
        is_sideway = book.startswith("SIDEWAY")
        be = 0.50 if is_sideway else 1.0 / 3.0
        # Evaluate realized net_r of samples the purged OOF meta-model would have taken
        sel = valid & (books_arr == book) & (oof_edge >= 0.05) & (oof_win > be)
        cnt = int(sel.sum())
        if cnt >= 15:
            vals = y_edge[sel]
            mean_r = float(vals.mean())
            se_r = float(vals.std(ddof=1) / np.sqrt(cnt)) if cnt > 1 else 0.0
            lcb = mean_r - 0.5 * se_r
            win_r = float((vals > 0).mean())
            enabled = bool(lcb > 0.0 and win_r > be)
        else:
            mean_r = se_r = lcb = win_r = None
            enabled = False
        book_policy[book] = dict(
            oof_selected=cnt,
            oof_mean_r=mean_r,
            oof_se_r=se_r,
            oof_lcb_r=lcb,
            oof_win_rate=win_r,
            enabled=enabled,
        )
    pbo = (
        float(np.mean([v <= 0.0 for v in split_oos_means]))
        if split_oos_means
        else 1.0
    )
    return dict(
        splits=len(splits),
        evaluated_splits=len(split_oos_means),
        pbo_nonpositive_oos_rate=pbo,
        mean_is_selected_r=float(np.mean(split_is_means)) if split_is_means else None,
        mean_oos_selected_r=float(np.mean(split_oos_means)) if split_oos_means else None,
        book_policy=book_policy,
    )


def predict(d, models, meta):
    x = d.copy()
    for key, m in models.items():
        cols = META_LIQ if key == "liquid" else META_NET
        x[key] = m.predict(x[cols], num_threads=2)
    for book, stats in meta["strategies"].items():
        use = x.book == book
        x.loc[use, "edge"] += stats["edge_adjustment"]
        x.loc[use, "p_win"] += stats["probability_adjustment"]
    x["p_win"] = x.p_win.clip(0, 1)
    x["liq_cut"] = meta["liquidity_rate"]
    # Attach causal CPCV NO-TRADE book flags from the training fold only
    bp = meta["cpcv"]["book_policy"]
    x["book_enabled"] = x["book"].map(
        {b: bool(bp[b]["enabled"]) for b in BOOKS}
    ).fillna(False)
    return x


def fit(d, names, y, left, folder):
    part, info = forecast(
        d[d.index < left + pd.DateOffset(months=2)],
        names,
        left,
        left + pd.DateOffset(months=2),
        folder,
    )
    # Keep only training labels that also pass CME holiday window
    t = training(y, left)
    t = t[d.loc[t.index, "cme_open"]]
    net = t.dropna(subset=["net_r"])
    if len(net) < 300 or t.liquid.nunique() < 2 or (net.net_r > 0).nunique() < 2:
        raise ValueError("Insufficient Phase 9 training observations")
    cpcv_meta = cpcv_evaluate(d, net)
    models = {}
    for key, objective in OBJECTIVES.items():
        target = {
            "liquid": t.liquid,
            "edge": net.net_r,
            "p_win": (net.net_r > 0).astype(int),
        }[key]
        cols = META_LIQ if key == "liquid" else META_NET
        m = lgb.train(
            dict(PARAMS, objective=objective),
            lgb.Dataset(d.loc[target.index, cols], label=target),
            num_boost_round=ROUNDS,
        )
        m.save_model(str(folder / f"p9-{key}-{left:%Y%m}.txt"))
        models[key] = m
    x = d.loc[net.index, META_NET]
    err = net.net_r - models["edge"].predict(x, num_threads=2)
    diff = (net.net_r > 0).astype(float) - models["p_win"].predict(x, num_threads=2)
    stats = {}
    for book in BOOKS:
        use = d.loc[net.index, "book"] == book
        count = int(use.sum())
        stats[book] = dict(
            labels=count,
            edge_adjustment=float(err[use].sum() / (count + SHRINK)),
            probability_adjustment=float(diff[use].sum() / (count + SHRINK)),
        )
    meta = info[0]
    meta.update(
        strategies=stats,
        cpcv=cpcv_meta,
        net_labels=len(net),
        liquidity_labels=len(t),
        liquidity_rate=float(t.liquid.mean()),
        last_known=utc(t.known_at.max()),
    )
    return predict(part, models, meta), meta


def orders(d, arm="adaptive_meta", mode="base", book="portfolio"):
    """Generate causal directional intents {-1, 0, +1} for a Phase 9 policy arm."""
    if arm not in ARMS:
        raise ValueError(f"Unknown Phase 9 arm: {arm}")
    if book not in ("portfolio", *BOOKS):
        raise ValueError("Unknown strategy")
    be = np.where(d["state"] == 2, 0.5, 1.0 / 3.0)
    ok = (
        setup(d).to_numpy()
        & d["cme_open"].to_numpy()
        & (d["state"] == d["forecast"]).to_numpy()
        & (d["confidence"] >= COSTS["min_confidence"]).to_numpy()
    )
    if mode not in ("instant", "wait"):
        ok &= (d["liquid"] >= d["liq_cut"]).to_numpy()
    if arm == "fixed_4book":
        ok &= (d["edge"] >= 0.05).to_numpy() & (d["p_win"] > be).to_numpy()
    elif arm == "adaptive_meta":
        # Adaptive NO-TRADE selector: book must pass CPCV OOF LCB > 0 AND meta margin
        ok &= (
            d["book_enabled"].to_numpy()
            & (d["edge"] >= 0.05).to_numpy()
            & (d["p_win"] > be + META_MARGIN).to_numpy()
        )
    elif arm == "vol_expansion":
        # Structural compression breakout for Trend, extreme Z fade for Sideway, with adaptive NO-TRADE
        trend_ok = (d["state"] < 2).to_numpy() & d["vol_break_ok"].to_numpy()
        side_ok = (
            (d["state"] == 2).to_numpy()
            & (d["z"].abs() >= 2.0).to_numpy()
            & (d["H1_adx"] < 22).to_numpy()
        )
        ok &= (trend_ok | side_ok) & (d["edge"] >= 0.05).to_numpy() & (d["p_win"] > be).to_numpy()
    if book != "portfolio":
        ok &= (d["book"] == book).to_numpy()
    return np.where(ok, d["direction"].to_numpy(), 0)


def spread_persistence(part, tape, arm="fixed_4book"):
    """Measure quote survival after first <=CAP tick within 30s (no hindsight)."""
    sig = orders(part, arm=arm, mode="base")
    ms, bid, ask, avail = tape.ms, tape.bid, tape.ask, tape.available
    idx = np.flatnonzero(sig)
    found = 0
    snap = {500: 0, 1000: 0, 2000: 0, 5000: 0}
    cont_1s = 0
    stamps = part.index.as_unit("ms").asi8
    for i in idx:
        ready = int(stamps[i]) + BAR
        k = find_quote(tape, ready, "base")
        if not isinstance(k, int):
            continue
        found += 1
        tk = int(ms[k])
        for dms in snap:
            k2 = int(ms.searchsorted(tk + dms))
            if k2 < len(ms) and avail[k2] and (ask[k2] - bid[k2]) <= CAP + 1e-9:
                snap[dms] += 1
        k1 = int(ms.searchsorted(tk + 1000))
        if k1 < len(ms) and np.all((ask[k : k1 + 1] - bid[k : k1 + 1]) <= CAP + 1e-9):
            cont_1s += 1
    denom = max(1, found)
    return dict(
        intents=int(len(idx)),
        found_within_30s=found,
        found_rate=float(found / max(1, len(idx))),
        persist_500ms=snap[500],
        persist_500ms_rate=float(snap[500] / denom) if found else None,
        persist_1000ms=snap[1000],
        persist_1000ms_rate=float(snap[1000] / denom) if found else None,
        persist_2000ms=snap[2000],
        persist_2000ms_rate=float(snap[2000] / denom) if found else None,
        persist_5000ms=snap[5000],
        persist_5000ms_rate=float(snap[5000] / denom) if found else None,
        continuous_1000ms=cont_1s,
        continuous_1000ms_rate=float(cont_1s / denom) if found else None,
    )
