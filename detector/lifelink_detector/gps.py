"""Where is the camera?  A fixed point, or a (t, lat, lon) track from a CSV."""
from __future__ import annotations

import bisect
import csv
from dataclasses import dataclass
from typing import Union


def _check(lat: float, lon: float, where: str) -> None:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"{where}: lat/lon out of range ({lat}, {lon})")


@dataclass(frozen=True)
class FixedGps:
    lat: float
    lon: float

    def __post_init__(self) -> None:
        _check(self.lat, self.lon, "FixedGps")

    def at(self, t: float) -> tuple[float, float]:
        return self.lat, self.lon


class CsvGps:
    """Looks up a position by video time with linear interpolation.

    CSV columns: ``t,lat,lon`` (seconds, degrees); a header row is optional.
    Times outside the file's range clamp to the first / last fix.  Linear
    interpolation of longitude does not handle the antimeridian.
    """

    def __init__(self, path: str) -> None:
        rows: list[tuple[float, float, float]] = []
        with open(path, newline="") as fh:
            for n, row in enumerate(csv.reader(fh), start=1):
                if not row or not "".join(row).strip():
                    continue
                try:
                    t, lat, lon = (float(c) for c in row[:3])
                except ValueError:
                    if n == 1:
                        continue  # header
                    raise ValueError(f"{path}:{n}: expected numeric t,lat,lon, got {row!r}") from None
                _check(lat, lon, f"{path}:{n}")
                rows.append((t, lat, lon))
        if not rows:
            raise ValueError(f"{path}: no GPS rows")
        rows.sort()
        self._t = [r[0] for r in rows]
        self._lat = [r[1] for r in rows]
        self._lon = [r[2] for r in rows]

    def at(self, t: float) -> tuple[float, float]:
        i = bisect.bisect_right(self._t, t)
        if i == 0:
            return self._lat[0], self._lon[0]
        if i == len(self._t):
            return self._lat[-1], self._lon[-1]
        t0, t1 = self._t[i - 1], self._t[i]
        f = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
        return (self._lat[i - 1] + f * (self._lat[i] - self._lat[i - 1]),
                self._lon[i - 1] + f * (self._lon[i] - self._lon[i - 1]))


GpsSource = Union[FixedGps, CsvGps]
