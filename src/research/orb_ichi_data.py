"""Read pinned public quotes for the ORB sell study, never write prior caches."""

import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from src.base import DATA
from src.research.phase8_source import ROOT, REVS, fetch, valid
from src.research.day_trader import Tape

RAW = DATA / "orb_ichi"


def sources():
    for year, weeks in [(2025, range(26, 49)), (2026, [48, 49])]:
        tree = json.loads((ROOT / f"tree-{year}.json").read_text("utf8"))
        rev = REVS[year]
        if tree["truncated"] or tree["sha"] != rev:
            raise ValueError("Wrong manifest")
        meta = {a["path"]: a for a in tree["tree"]}
        for w in weeks:
            name = f"XAUUSD_{year}_w{w:02d}.csv.gz"
            key = "data/tick/" + name
            dest = ROOT if w == 48 else RAW
            yield (
                dest / name,
                meta[key],
                f"https://raw.githubusercontent.com/Touhid-HZ/xauusd-tick-data-{year}/{rev}/{key}",
            )


def download():
    RAW.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        if not all(pool.map(fetch, [row for row in sources() if row[0].parent == RAW])):
            raise ValueError("Missing public ticks")


def extra(year):
    last = -1
    for path, item, _ in sources():
        if str(year) not in path.name:
            continue
        if not valid(path, item):
            raise ValueError(path.name)
        df = pd.read_csv(path, engine="pyarrow")
        ms = pd.DatetimeIndex(pd.to_datetime(df.timestamp, utc=True)).as_unit("ms").asi8
        lower, upper = (
            ("2025-07-01", "2025-12-01")
            if year == 2025
            else ("2026-12-01", "2026-12-05")
        )
        left, right = ms.searchsorted(
            pd.to_datetime([lower, upper], utc=True).as_unit("ms").asi8
        )
        if ms[left] <= last or (np.diff(ms) < 0).any():
            raise ValueError("Unordered ticks")
        last = ms[right - 1]
        x = df.iloc[left:right]
        yield Tape(
            ms[left:right],
            x.bid.to_numpy(),
            x.ask.to_numpy(),
            np.minimum(x.bid_volume.to_numpy(), x.ask_volume.to_numpy()),
        )


if __name__ == "__main__":
    download()
