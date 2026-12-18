"""Pre-known CME Globex Gold session & holiday schedule (UTC, DST-aware)."""

from functools import lru_cache
import numpy as np
import pandas as pd
import pandas_market_calendars as mcal

CALENDAR_NAME = "CMEGlobex_Gold"
DEFAULT_MAX_HOLD_MS = 4 * 3_600_000
DEFAULT_BUFFER_MS = 30 * 60_000
DAILY_CUTOFF_MS = 16 * 3_600_000
DAY_MS = 86_400_000


@lru_cache(maxsize=8)
def cme_gold_schedule(start_date: str, end_date: str):
    """Return sorted UTC open/close millisecond arrays from CMEGlobex_Gold."""
    cal = mcal.get_calendar(CALENDAR_NAME)
    sched = cal.schedule(start_date=start_date, end_date=end_date)
    opens = (
        pd.DatetimeIndex(sched["market_open"]).tz_convert("UTC").as_unit("ms").asi8
    )
    closes = (
        pd.DatetimeIndex(sched["market_close"]).tz_convert("UTC").as_unit("ms").asi8
    )
    return opens, closes, sched


def session_close_ms(stamp_ms: int, opens: np.ndarray, closes: np.ndarray):
    """Return upcoming CME session close (ms) if stamp_ms is inside an open session."""
    pos = int(np.searchsorted(opens, stamp_ms, side="right")) - 1
    if pos < 0:
        return None
    if opens[pos] <= stamp_ms < closes[pos]:
        return int(closes[pos])
    return None


def entry_allowed(
    scheduled_ms: int,
    opens: np.ndarray,
    closes: np.ndarray,
    max_hold_ms: int = DEFAULT_MAX_HOLD_MS,
    buffer_ms: int = DEFAULT_BUFFER_MS,
) -> bool:
    """True only when inside an open CME Gold session with room for max hold + buffer."""
    if scheduled_ms % DAY_MS >= DAILY_CUTOFF_MS:
        return False
    close_ms = session_close_ms(scheduled_ms, opens, closes)
    if close_ms is None:
        return False
    return scheduled_ms + max_hold_ms + buffer_ms <= close_ms


def holiday_mask(
    index: pd.DatetimeIndex,
    bar_ms: int = 900_000,
    max_hold_ms: int = DEFAULT_MAX_HOLD_MS,
    buffer_ms: int = DEFAULT_BUFFER_MS,
) -> np.ndarray:
    """Vectorized causal mask for decision bar closes (entry scheduled at close + bar_ms)."""
    if len(index) == 0:
        return np.zeros(0, dtype=bool)
    start = (index.min() - pd.Timedelta(days=5)).strftime("%Y-%m-%d")
    end = (index.max() + pd.Timedelta(days=5)).strftime("%Y-%m-%d")
    opens, closes, _ = cme_gold_schedule(start, end)
    scheduled = index.as_unit("ms").asi8 + bar_ms
    pos = np.searchsorted(opens, scheduled, side="right") - 1
    valid_pos = pos >= 0
    safe_pos = np.clip(pos, 0, max(0, len(opens) - 1))
    in_session = (
        valid_pos & (opens[safe_pos] <= scheduled) & (scheduled < closes[safe_pos])
    )
    within_close = in_session & (
        scheduled + max_hold_ms + buffer_ms <= closes[safe_pos]
    )
    return within_close & ((scheduled % DAY_MS) < DAILY_CUTOFF_MS)


def audit_tape_gaps(tape, start_date: str, end_date: str):
    """Compare observed >1h non-routine gaps in tick tape against CMEGlobex_Gold."""
    opens, closes, _ = cme_gold_schedule(start_date, end_date)
    ms = tape.ms
    diffs = np.diff(ms)
    big = np.flatnonzero(diffs > 3_600_000)
    matched, unmatched = [], []
    for idx in big:
        t0 = pd.Timestamp(int(ms[idx]), unit="ms", tz="UTC")
        t1 = pd.Timestamp(int(ms[idx + 1]), unit="ms", tz="UTC")
        gap_h = float(diffs[idx] / 3_600_000)
        is_daily = t0.hour in (20, 21) and 0.9 <= gap_h <= 1.2
        is_wknd = t0.weekday() == 4 and t0.hour in (20, 21) and 48.0 <= gap_h <= 52.0
        if is_daily or is_wknd:
            continue
        close_ms = session_close_ms(int(ms[idx]), opens, closes)
        # Allow ticks stopping up to 5 minutes before official CME close
        err_min = (
            float((close_ms - int(ms[idx])) / 60_000) if close_ms is not None else None
        )
        entry = dict(
            last_tick_utc=t0.strftime("%Y-%m-%dT%H:%M:%SZ"),
            next_tick_utc=t1.strftime("%Y-%m-%dT%H:%M:%SZ"),
            gap_hours=round(gap_h, 2),
            cme_close_utc=(
                pd.Timestamp(close_ms, unit="ms", tz="UTC").strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                )
                if close_ms is not None
                else None
            ),
            close_minus_last_min=round(err_min, 2) if err_min is not None else None,
        )
        if err_min is not None and -5.0 <= err_min <= 10.0:
            matched.append(entry)
        else:
            unmatched.append(entry)
    return dict(
        calendar=CALENDAR_NAME,
        anomaly_gaps=len(matched) + len(unmatched),
        matched_cme_holidays=len(matched),
        unmatched_outages=len(unmatched),
        matched=matched,
        unmatched=unmatched,
    )
